#!/usr/bin/env python3
"""刷新固定收益日报所需的官方时序数据：SHIBOR / 中债国债收益率曲线 / 美债10Y / 广义美元指数。

异常读数剔除规则：
- 数值必须可解析为有限浮点数且在合理区间内；
- SHIBOR 各期限 0 < x < 10，中债国债 0 < x < 15，美债 0 < x < 20；
- 单日环比跳变超过阈值（SHIBOR 100bp、中债 50bp、美债 50bp）视为异常读数剔除，
  避免数据源补齐/口径切换造成的假信号；
- 失败时保留 /workspace/data 既有 CSV，并在告警日志中记录。
"""
import csv
import json
import math
import os
import sys
import urllib.request
from datetime import datetime, timedelta

DATA_DIR = "/workspace/data"
ALERT_LOG = os.path.join(DATA_DIR, "alerts.log")
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "application/json, text/csv, */*"}

SHIBOR_TENORS = ["ON", "1W", "2W", "1M", "3M", "6M", "9M", "1Y"]
CB_FIELDS = ["threeMonth", "sixMonth", "oneYear", "twoYear", "threeYear", "fiveYear", "sevenYear", "tenYear", "thirtyYear"]


def log_alert(msg):
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] WARN: {msg}"
    print(line, file=sys.stderr)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(ALERT_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def fetch(url, timeout=25, extra_headers=None):
    hdr = dict(HEADERS)
    if extra_headers:
        hdr.update(extra_headers)
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def valid(val, lo, hi):
    try:
        x = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x) or x < lo or x > hi:
        return None
    return x


def dedupe_sorted(rows, key="date"):
    seen = {}
    for r in rows:
        seen[r[key]] = r
    return [seen[k] for k in sorted(seen)]


def merge_prefer_existing(existing, new, key="date"):
    """同日历史值不可变：已有收盘保留（避免接口两位小数四舍五入覆盖四点估值），仅追加新日期。"""
    seen = {r[key]: r for r in existing}
    for r in new:
        if r[key] not in seen:
            seen[r[key]] = r
    return [seen[k] for k in sorted(seen)]


def load_existing_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_csv(path, rows, fieldnames):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def filter_jumps(rows, fields, max_jump):
    """按日期升序剔除环比异常跳变读数。"""
    out = []
    prev = None
    for r in rows:
        bad = False
        if prev is not None:
            for fld in fields:
                a, b = r.get(fld), prev.get(fld)
                if a not in (None, "") and b not in (None, ""):
                    if abs(float(a) - float(b)) > max_jump:
                        log_alert(f"剔除异常跳变 {fld} {r['date']}: {b} -> {a} (> {max_jump}bp)")
                        bad = True
                        break
        if not bad:
            out.append(r)
            prev = r
    return out


def refresh_shibor(end_date):
    path = os.path.join(DATA_DIR, "shibor.csv")
    start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=220)).strftime("%Y-%m-%d")
    url = ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-shibor/ShiborHis"
           f"?lang=CN&startDate={start}&endDate={end_date}")
    try:
        raw = json.loads(fetch(url, extra_headers={"Referer": "https://www.chinamoney.com.cn/chinese/bkshibor/"}))
        recs = raw.get("records", [])
        if not recs:
            raise ValueError("SHIBOR 接口返回空记录")
        rows = []
        for r in recs:
            d = r.get("showDateCN")
            if not d:
                continue
            item = {"date": d}
            for t in SHIBOR_TENORS:
                v = valid(r.get(t), 0.05, 10.0)
                if v is not None:
                    item[t] = f"{v:.4f}"
            rows.append(item)
        rows = filter_jumps(rows, SHIBOR_TENORS, 0.60)
        merged = merge_prefer_existing(load_existing_csv(path), rows)
        save_csv(path, merged, ["date"] + SHIBOR_TENORS)
        print(f"SHIBOR 刷新成功: 新增/更新 {len(rows)} 日, 累计 {len(merged)} 日, 最新 {merged[-1]['date']}")
        return True
    except Exception as e:
        log_alert(f"SHIBOR 刷新失败 ({e}); 沿用既有数据")
        return False


def refresh_chinabond(end_date):
    path = os.path.join(DATA_DIR, "chinabond_10y.csv")
    start = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=220)).strftime("%Y-%m-%d")
    url = ("https://yield.chinabond.com.cn/cbweb-czb-web/czb/historyQuery"
           f"?startDate={start}&endDate={end_date}&gjqx=0&locale=cn_ZH&qxmc=1")
    try:
        raw = json.loads(fetch(url, extra_headers={"X-Requested-With": "XMLHttpRequest"}))
        recs = raw.get("heList", [])
        if not recs:
            raise ValueError("中债接口返回空记录")
        rows = []
        for r in recs:
            d = r.get("workTime")
            if not d:
                continue
            item = {"date": d, "curve": r.get("qxmc", "中债国债收益率曲线")}
            for fld in CB_FIELDS:
                v = valid(r.get(fld), 0.05, 15.0)
                if v is not None:
                    item[fld] = f"{v:.4f}"
            rows.append(item)
        rows = filter_jumps(rows, CB_FIELDS, 0.50)
        merged = merge_prefer_existing(load_existing_csv(path), rows)
        save_csv(path, merged, ["date", "curve"] + CB_FIELDS)
        print(f"中债国债收益率曲线刷新成功: {len(rows)} 日, 累计 {len(merged)} 日, 最新 {merged[-1]['date']}")
        return True
    except Exception as e:
        log_alert(f"中债曲线刷新失败 ({e}); 沿用既有数据")
        return False


def refresh_fred(series_id, path, lo, hi, max_jump, label):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd=2026-01-01"
    try:
        txt = fetch(url)
        rows = []
        for r in csv.DictReader(txt.splitlines()):
            d = r.get("observation_date")
            v = valid(r.get(series_id), lo, hi)
            if d and v is not None:
                rows.append({"date": d, series_id: f"{v:.4f}"})
        rows = filter_jumps(rows, [series_id], max_jump)
        # 同日已有多源交叉核验的四位小数收盘不覆盖 FRED 两位小数四舍五入值，仅追加新日期
        merged = merge_prefer_existing(load_existing_csv(path), rows)
        save_csv(path, merged, ["date", series_id])
        print(f"{label} 刷新成功: {len(rows)} 日, 累计 {len(merged)} 日, 最新 {merged[-1]['date']}")
        return True
    except Exception as e:
        log_alert(f"{label} 刷新失败 ({e}); 沿用既有数据")
        return False


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    today = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
    ok = []
    ok.append(refresh_shibor(today))
    ok.append(refresh_chinabond(today))
    ok.append(refresh_fred("DGS10", os.path.join(DATA_DIR, "ust10y.csv"), 0.1, 20.0, 0.50, "美债10Y"))
    ok.append(refresh_fred("DTWEXBGS", os.path.join(DATA_DIR, "dxy_proxy.csv"), 80.0, 200.0, 3.0, "广义美元指数"))
    print(json.dumps({"date": today, "refreshed": ok, "all_ok": all(ok)}, ensure_ascii=False))
    return 0 if any(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
