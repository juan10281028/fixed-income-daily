#!/usr/bin/env bash
# 每日固定收益市场日报全流程管线
# 用法: bash /workspace/scripts/run_pipeline.sh YYYY-MM-DD
# 任一步失败记录告警并继续，使用 /workspace/data 既有数据降级产出。
set -u

DATE="${1:-$(date +%Y-%m-%d)}"
ROOT="/workspace"
DATA="$ROOT/data"
SITE="$ROOT/site"
SCRIPTS="$ROOT/scripts"
ALERT="$DATA/alerts.log"
PUBLISH_JS="/root/.codebuddy/skills/sites/scripts/publish.js"
mkdir -p "$DATA" "$SITE"

warn() {
  local msg="[$(date '+%Y-%m-%d %H:%M:%S')] WARN: $*"
  echo "$msg" >&2
  echo "$msg" >> "$ALERT"
}
step() { echo "[$(date '+%H:%M:%S')] $*"; }

step "=== 固定收益日报管线启动: $DATE ==="

# 1) 刷新 SHIBOR / 中债10Y / 美债10Y / 广义美元指数
if python3 "$SCRIPTS/refresh_data.py" "$DATE"; then
  step "数据刷新完成"
else
  warn "数据刷新部分/全部失败，继续使用 /workspace/data 既有数据"
fi

# 2) 运行 CAP 模型（先于主报告，主报告需引用 CAP 回测与预测结果）
if python3 "$SCRIPTS/cap_model.py" "$DATE"; then
  step "CAP 模型生成完成: $SITE/model_report_cap.html"
else
  warn "CAP 模型失败，沿用既有 model_report_cap.html（如存在）"
  [ -f "$SITE/model_report_cap.html" ] || warn "无可用 CAP 报告文件"
fi

# 3) 生成主报告（版式来自 report_template.py）
if python3 "$SCRIPTS/build_report.py" "$DATE"; then
  step "主报告生成完成: $SITE/index.html"
else
  warn "主报告生成失败，沿用既有 index.html（如存在）"
fi

# 4) 发布站点并维护 links.json
if [ "${SKIP_PUBLISH:-0}" != "1" ] && [ -f "$PUBLISH_JS" ]; then
  step "发布静态站点..."
  PUB_OUT="$(node "$PUBLISH_JS" --dir "$SITE" --language static 2>&1)" || warn "发布脚本返回非零: $(echo "$PUB_OUT" | tail -c 400)"
  echo "$PUB_OUT" | tail -c 1200
  PARSE_CODE='
import sys, json, re
raw = sys.stdin.read()
url = None
for line in reversed(raw.splitlines()):
    line = line.strip()
    try:
        obj = json.loads(line)
        if isinstance(obj, dict) and obj.get("shareLink"):
            url = obj["shareLink"]
            break
    except Exception:
        pass
if not url:
    m = re.findall(r"\"shareLink\"\s*:\s*\"([^\"]+)\"", raw)
    if m: url = m[-1]
print(url or "")
'
  SHARE="$(printf '%s\n' "$PUB_OUT" | python3 -c "$PARSE_CODE")"
  if [ -n "$SHARE" ]; then
    python3 - "$DATE" "$SHARE" <<'PY'
import json, os, sys
from urllib.parse import urlsplit, urlunsplit
date, share = sys.argv[1], sys.argv[2]
p = "/workspace/site/links.json"
try:
    links = json.load(open(p, encoding="utf-8"))
    if not isinstance(links, dict): links = {}
except Exception:
    links = {}
parts = urlsplit(share)
def with_path(path):
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
base = with_path("/") if parts.path in ("", "/") else share
links[date] = base
links[f"{date}-model-cap"] = with_path("/model_report_cap.html")
json.dump(links, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("links.json 已更新:", date, links[date], "|", links[f"{date}-model-cap"])
PY
  else
    warn "未获取到分享链接，links.json 写入本地相对路径降级链接"
    python3 - "$DATE" <<'PY'
import json, sys
date = sys.argv[1]
p = "/workspace/site/links.json"
try: links = json.load(open(p, encoding="utf-8"))
except Exception: links = {}
links[date] = "/workspace/site/index.html"
links[f"{date}-model-cap"] = "/workspace/site/model_report_cap.html"
json.dump(links, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
  fi
else
  warn "跳过发布步骤，links.json 写入本地路径"
  python3 - "$DATE" <<'PY'
import json, sys
date = sys.argv[1]
p = "/workspace/site/links.json"
try: links = json.load(open(p, encoding="utf-8"))
except Exception: links = {}
links[date] = "/workspace/site/index.html"
links[f"{date}-model-cap"] = "/workspace/site/model_report_cap.html"
json.dump(links, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
fi

# 5) 同步到 GitHub（已配置 origin 时；失败只告警不中断本地流程）
if [ "${GITHUB_SYNC:-1}" = "1" ] && [ -d "$ROOT/.git" ] && git -C "$ROOT" remote 2>/dev/null | grep -q '^origin$'; then
  if [ -f "$SCRIPTS/sync_github.py" ]; then
    step "同步报告至 GitHub..."
    if python3 "$SCRIPTS/sync_github.py" "$DATE"; then
      step "GitHub 同步完成"
    else
      warn "GitHub 同步失败（本地报告不受影响），稍后可手动重跑 sync_github.py"
    fi
  fi
else
  step "跳过 GitHub 同步（未配置 origin 或 GITHUB_SYNC=0）"
fi

step "=== 管线结束: $DATE ==="
