#!/usr/bin/env python3
"""把 /workspace/site 同步到 GitHub：main 分支 docs/ 作为 Pages 站点，并自动更新 README 报告链接。

用法:
  python3 scripts/sync_github.py 2027-01-01
  python3 scripts/sync_github.py 2027-01-01 --repo owner/repo [--pages-base https://owner.github.io/repo/]
  python3 scripts/sync_github.py 2027-01-01 --dry-run      # 只生成 docs/ 与 README，不 commit/push

Token: 优先读取环境变量 GITHUB_TOKEN；未设置时尝试从 GitHub 连接器网关获取。
Token 不会写入 .git/config，推送时仅在命令行临时使用，输出中会做脱敏。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path("/workspace")
SITE = ROOT / "site"
DOCS = ROOT / "docs"
README = ROOT / "README.md"
LINKS = SITE / "links.json"
REPORT_RE = re.compile(r"<!-- REPORT:START -->.*?<!-- REPORT:END -->", re.S)
GET_TOKEN = "/root/.codebuddy/skills/github-connector/scripts/get_token.sh"

REPORT_FILES = ["index.html", "model_report_cap.html", "links.json"]

README_HEAD = """# 每日固定收益市场报告

每日自动生成的中国固定收益（债券）市场报告与「当下数据推演（CAP）」预测模型，覆盖货币政策与资金面、SHIBOR、国债收益率曲线、政金债/金融债发行、重要新闻、同业存单一二级价格、美元与美联储动态、早盘预测与一周情景推演，以及模型误差复盘。

> 所有结论仅供参考，非投资建议。

## 报告入口

<!-- REPORT:START -->
<!-- REPORT:END -->

## 目录结构

- `site/`：最新一期站点源文件（`index.html`、`model_report_cap.html`、`links.json`）
- `docs/`：GitHub Pages 发布目录（根为最新一期，`archive/<日期>/` 为历史归档）
- `scripts/`：日报管线（数据刷新、CAP 模型、报告生成、GitHub 同步）
- `data/`：市场快照、时序数据与模型校准日志
"""


def sh(cmd, env=None, cwd=ROOT):
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, env=env)


def git(*args, check=False):
    p = sh(["git", *args])
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败: {p.stderr.strip()[:400]}")
    return p


def load_links():
    try:
        d = json.loads(LINKS.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def report_dates(links):
    dates = [k for k in links if re.fullmatch(r"\d{4}-\d{2}-\d{2}", k or "")]
    return sorted(dates, reverse=True)


def resolve_token():
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    local = Path("/root/.github_daily_token")
    if local.exists():
        tok = local.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    if not Path(GET_TOKEN).exists():
        return ""
    p = sh(["bash", "-c", f'source "{GET_TOKEN}" github >/dev/null 2>&1; printf %s "$GITHUB_TOKEN"'])
    return (p.stdout or "").strip()


def remote_repo():
    p = git("remote", "get-url", "origin")
    if p.returncode != 0:
        return ""
    m = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(?:\.git)?$", p.stdout.strip())
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def pages_base_for(repo):
    owner, name = repo.split("/", 1)
    if name.lower() == f"{owner.lower()}.github.io":
        return f"https://{owner.lower()}.github.io/"
    return f"https://{owner.lower()}.github.io/{name}/"


def page_url(date, latest, links, base, kind="main"):
    """返回某日主报告或 CAP 报告的公开链接；无归档或 Pages 基址时回退到 links.json 的 WorkBuddy 链接。"""
    key = date if kind == "main" else f"{date}-model-cap"
    if base:
        if date == latest:
            return base if kind == "main" else f"{base}model_report_cap.html"
        name = "index.html" if kind == "main" else "model_report_cap.html"
        if (DOCS / "archive" / date / name).exists():
            return f"{base}archive/{date}/{name}"
    return links.get(key, "")


def build_block(links, latest, base):
    rows = []
    for d in report_dates(links):
        m = page_url(d, latest, links, base, "main")
        c = page_url(d, latest, links, base, "cap")
        rows.append(f"| {d} | [市场报告]({m}) | [CAP 推演模型]({c}) |")
    wb_main = links.get(latest, "")
    wb_cap = links.get(f"{latest}-model-cap", "")
    head = ""
    if wb_main.startswith("http") and wb_cap.startswith("http"):
        head += (f"**国内直连（推荐，{latest}）**：[市场报告]({wb_main})"
                 f" · [CAP 推演模型]({wb_cap})\n\n")
    head += (f"**最新一期（{latest}）**：[市场报告]({page_url(latest, latest, links, base, 'main')})"
             f" · [CAP 推演模型]({page_url(latest, latest, links, base, 'cap')})")
    table = "| 日期 | 主报告 | CAP 推演模型 |\n|---|---|---|\n" + "\n".join(rows)
    return f"<!-- REPORT:START -->\n{head}\n\n{table}\n<!-- REPORT:END -->"


def sync_docs(date):
    """site/ 同步到 docs/：根目录为最新一期，archive/<date>/ 留档。"""
    DOCS.mkdir(exist_ok=True)
    (DOCS / ".nojekyll").touch()  # 静态 HTML 直接发布，跳过 Jekyll 构建
    for name in REPORT_FILES:
        src = SITE / name
        if src.exists():
            shutil.copy2(src, DOCS / name)
    arch = DOCS / "archive" / date
    arch.mkdir(parents=True, exist_ok=True)
    for name in REPORT_FILES:
        src = SITE / name
        if src.exists():
            shutil.copy2(src, arch / name)
    # 归档目录内的相对链接（model_report_cap.html）天然可用
    return [p for p in (arch / n for n in REPORT_FILES) if p.exists()]


def update_readme(links, latest, base):
    block = build_block(links, latest, base)
    if README.exists():
        text = README.read_text(encoding="utf-8")
        if REPORT_RE.search(text):
            text = REPORT_RE.sub(lambda _: block, text)
        else:
            text = text.rstrip() + "\n\n## 报告入口\n\n" + block + "\n"
    else:
        text = README_HEAD.replace("<!-- REPORT:START -->\n<!-- REPORT:END -->", block)
    README.write_text(text, encoding="utf-8")


def ensure_git():
    if not (ROOT / ".git").exists():
        git("init", "-b", "main", check=True)
    if not git("config", "user.name").stdout.strip():
        git("config", "user.name", "fixed-income-daily-bot")
    if not git("config", "user.email").stdout.strip():
        git("config", "user.email", "bot@users.noreply.github.com")
    gi = ROOT / ".gitignore"
    if not gi.exists():
        gi.write_text(".codebuddy/\n.cloudstudio\n__pycache__/\n*.pyc\n", encoding="utf-8")


def commit(msg):
    git("add", "-A")
    st = git("status", "--porcelain").stdout.strip()
    if not st:
        return False
    p = git("commit", "-m", msg)
    if p.returncode != 0:
        raise RuntimeError(f"git commit 失败: {(p.stderr or p.stdout).strip()[:400]}")
    return True


def api(method, path, token, payload=None):
    import urllib.request, urllib.error
    url = "https://api.github.com" + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode()
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            body = json.loads(body)
        except Exception:
            pass
        return e.code, body
    except Exception as e:  # noqa: BLE001
        return 0, {"message": str(e)}


def ensure_repo(repo, token):
    code, body = api("GET", f"/repos/{repo}", token)
    if code == 200:
        return True, "仓库已存在"
    code, body = api("POST", "/user/repos", token, {
        "name": repo.split("/", 1)[1],
        "description": "每日固定收益市场报告与CAP推演模型（仅供参考，非投资建议）",
        "private": False,
    })
    if code == 201:
        return True, "仓库已创建"
    msg = body.get("message") if isinstance(body, dict) else str(body)
    return False, f"创建仓库失败 HTTP {code}: {msg}"


def enable_pages(repo, token, branch="main", path="/docs"):
    code, body = api("GET", f"/repos/{repo}/pages", token)
    if code == 200:
        srcd = (body or {}).get("source") or {}
        if srcd.get("branch") == branch and srcd.get("path") == path:
            return True, "Pages 已启用"
    method = "POST" if code == 404 else "PUT"
    code, body = api(method, f"/repos/{repo}/pages", token, {"source": {"branch": branch, "path": path}})
    if code in (201, 204):
        return True, "Pages 已启用（main:/docs）"
    msg = body.get("message") if isinstance(body, dict) else str(body)
    return False, f"启用 Pages 失败 HTTP {code}: {msg}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("date", nargs="?", default="", help="发布日期 YYYY-MM-DD，默认取 links.json 最新日期")
    ap.add_argument("--repo", default="", help="GitHub 仓库 owner/repo，默认读取 origin remote")
    ap.add_argument("--pages-base", default="", help="Pages 基址，默认按 repo 推断")
    ap.add_argument("--dry-run", action="store_true", help="只生成 docs/ 与 README，不提交/推送")
    ap.add_argument("--no-pages", action="store_true", help="不调用 API 启用 Pages")
    ap.add_argument("--token", default="", help="GitHub Token（默认取环境变量或连接器网关）")
    args = ap.parse_args()

    links = load_links()
    dates = report_dates(links)
    date = args.date or (dates[0] if dates else "")
    if not date:
        print("错误：缺少日期且 links.json 无记录", file=sys.stderr)
        return 2
    latest = dates[0] if dates else date

    repo = args.repo or remote_repo()
    base = args.pages_base or (pages_base_for(repo) if repo else "")
    arch = sync_docs(date)
    update_readme(links, latest, base)
    print(f"docs 已同步：{len(arch)} 个归档文件；README 链接基址：{base or '（未定，回退 WorkBuddy 链接）'}")
    if args.dry_run:
        print("dry-run：跳过 git 提交与推送")
        return 0

    ensure_git()
    committed = commit(f"daily report {date}")
    print("git commit：" + ("已提交" if committed else "无变更"))

    token = args.token or resolve_token()
    if not token:
        print("未获取到 GitHub Token，跳过推送", file=sys.stderr)
        return 3
    if not repo:
        print("未配置 GitHub 仓库（--repo 或 origin remote），跳过推送", file=sys.stderr)
        return 4

    ok, msg = ensure_repo(repo, token)
    if not ok:
        print(msg, file=sys.stderr)
        return 5
    if not remote_repo():
        git("remote", "add", "origin", f"https://github.com/{repo}.git")

    push_url = f"https://x-access-token:{token}@github.com/{repo}.git"
    p = sh(["git", "push", push_url, "main:main"])
    if p.returncode != 0:
        err = (p.stderr or p.stdout).replace(token, "***").strip()[:500]
        print(f"git push 失败：{err}", file=sys.stderr)
        return 6
    print(f"已推送至 https://github.com/{repo}")

    if not args.no_pages:
        ok, msg = enable_pages(repo, token)
        print(msg)
        if ok:
            print(f"GitHub Pages：{base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
