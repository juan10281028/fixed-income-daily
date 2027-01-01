#!/usr/bin/env python3
"""每日固定收益市场报告版式模板与纯 SVG 图表组件。

版式约定：深蓝页眉 + 关键指标卡片 + 分节卡片 + 轻量数据表 + 内联 SVG 图表，
无外部 JS/CSS 依赖，便于静态站点公开发布与离线打开。
"""
import html
import math
from datetime import datetime

PALETTE = ["#1d5fa8", "#c0392b", "#0f8a5f", "#8e44ad", "#d68910", "#16a085", "#7f8c8d", "#e67e22"]


def esc(s):
    return html.escape(str(s))


def css():
    return """
:root{--navy:#0f2744;--blue:#1d5fa8;--accent:#c0392b;--bg:#f4f7fb;--card:#fff;--line:#dbe3ee;--txt:#1f2d3d;--muted:#64748b;--green:#0f8a5f}
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--txt);line-height:1.65;font-size:14px}
header{background:linear-gradient(120deg,var(--navy),var(--blue));color:#fff;padding:30px 32px 26px}
header h1{margin:0 0 8px;font-size:26px;letter-spacing:.3px}
header .sub{opacity:.88;font-size:13px;display:flex;flex-wrap:wrap;gap:18px}
.wrap{max-width:1200px;margin:0 auto;padding:22px 20px 40px}
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:18px}
.kpi .box{background:#fff;border:1px solid var(--line);border-radius:9px;padding:13px 15px;box-shadow:0 1px 3px rgba(15,39,68,.04)}
.kpi .box .lbl{color:var(--muted);font-size:12px}
.kpi .box .val{font-size:21px;font-weight:700;color:var(--navy);line-height:1.35}
.kpi .box .chg{font-size:12px;color:var(--muted)}
.up{color:var(--accent)}.down{color:var(--green)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px 22px;margin-bottom:18px;box-shadow:0 1px 4px rgba(15,39,68,.05)}
.card h2{margin:0 0 12px;font-size:17px;color:var(--navy);border-left:4px solid var(--blue);padding-left:10px}
.card h3{font-size:14px;color:var(--blue);margin:18px 0 8px}
table.dt{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}
table.dt th,table.dt td{border-bottom:1px solid var(--line);padding:8px 10px;text-align:right;white-space:nowrap}
table.dt th:first-child,table.dt td:first-child,.dt .left{text-align:left;white-space:normal}
table.dt th{background:#eef3fa;color:var(--navy);font-weight:600}
table.dt tbody tr:hover{background:#f8fbff}
.scroll{overflow-x:auto}
.tag{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:600}
.tag.b{background:#e3f0ff;color:#1d5fa8}.tag.r{background:#fdeaea;color:var(--accent)}.tag.g{background:#e5f6ef;color:var(--green)}.tag.y{background:#fff4e0;color:#9a6700}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}}
.view{background:#fbfdff;border:1px solid var(--line);border-radius:8px;padding:8px;margin-top:10px;overflow-x:auto}
.view svg{display:block;width:100%;height:auto;min-width:640px}
.note{background:#fff9e9;border-left:3px solid #e6a23c;padding:10px 14px;font-size:12.5px;color:#6b4d16;margin-top:12px;border-radius:0 6px 6px 0}
.callout{background:#eef5ff;border-left:4px solid var(--blue);padding:14px 16px;margin:10px 0;border-radius:0 7px 7px 0}
.callout strong{color:var(--navy)}
ul{margin:8px 0;padding-left:20px}li{margin:6px 0}
.foot{text-align:center;color:var(--muted);font-size:12px;margin-top:24px;border-top:1px solid var(--line);padding-top:16px}
a{color:var(--blue);text-decoration:none;font-weight:600}a:hover{text-decoration:underline}
.chart-legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:var(--muted);padding:4px 8px 0}
.chart-legend i{display:inline-block;width:14px;height:3px;vertical-align:middle;margin-right:5px;border-radius:2px}
"""


def shell(title, date, subtitle, body):
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><style>{css()}</style></head><body>
<header><h1>{esc(title)}</h1><div class="sub"><span>日期：{esc(date)}</span><span>{esc(subtitle)}</span><span>结论标注：仅供参考，非投资建议</span></div></header>
<div class="wrap">{body}</div></body></html>"""


def table(headers, rows, cls=""):
    out = [f'<div class="scroll"><table class="dt {cls}"><thead><tr>']
    for h in headers:
        out.append(f"<th>{esc(h)}</th>")
    out.append("</tr></thead><tbody>")
    for r in rows:
        out.append("<tr>")
        for c in r:
            out.append(f"<td>{c}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def fmt_chg(v, unit="bp", digits=2):
    if v is None:
        return "—"
    cls = "up" if v > 0 else ("down" if v < 0 else "")
    return f'<span class="{cls}">{v:+.{digits}f} {unit}</span>'


def line_chart(series, dates, baselines=None, title="", y_label="%", width=1080, height=310,
               pad=(54, 22, 46, 66), digits=3):
    """series: list of (name, [values])；baselines: list of (name, value, color)。纯内联 SVG。"""
    if not series or not dates:
        return ""
    pl, pr, pt, pb = pad
    iw, ih = width - pl - pr, height - pt - pb
    all_vals = [v for _, vals in series for v in vals if v is not None]
    for _, bv, _ in (baselines or []):
        all_vals.append(bv)
    if not all_vals:
        return ""
    lo, hi = min(all_vals), max(all_vals)
    span = hi - lo
    if span < 1e-6:
        lo -= 0.05; hi += 0.05; span = hi - lo
    margin = span * 0.10
    lo -= margin; hi += margin; span = hi - lo

    def X(i):
        return pl + (iw * i / max(len(dates) - 1, 1))

    def Y(v):
        return pt + ih * (1 - (v - lo) / span)

    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{esc(title)}">']
    out.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fbfdff"/>')
    # 网格与 Y 轴
    for k in range(5):
        y = pt + ih * k / 4
        val = hi - span * k / 4
        out.append(f'<line x1="{pl}" y1="{y:.1f}" x2="{width-pr}" y2="{y:.1f}" stroke="#e5ecf5" stroke-width="1"/>')
        out.append(f'<text x="{pl-8}" y="{y+4:.1f}" text-anchor="end" font-size="11" fill="#64748b">{val:.{digits}f}</text>')
    out.append(f'<text x="{pl-8}" y="{pt-8}" text-anchor="end" font-size="11" fill="#64748b">{esc(y_label)}</text>')
    # X 轴日期标签
    n = len(dates)
    tick_idx = sorted(set([0, n // 4, n // 2, 3 * n // 4, n - 1]))
    for i in tick_idx:
        x = X(i)
        out.append(f'<line x1="{x:.1f}" y1="{pt+ih}" x2="{x:.1f}" y2="{pt+ih+5}" stroke="#94a3b8"/>')
        out.append(f'<text x="{x:.1f}" y="{pt+ih+19}" text-anchor="middle" font-size="10.5" fill="#64748b">{esc(dates[i][5:])}</text>')
    # 基准中枢参考线
    for bname, bval, bcolor in (baselines or []):
        y = Y(bval)
        out.append(f'<line x1="{pl}" y1="{y:.1f}" x2="{width-pr}" y2="{y:.1f}" stroke="{bcolor}" stroke-width="1.2" stroke-dasharray="6,4" opacity="0.8"/>')
        out.append(f'<text x="{width-pr-4}" y="{y-4:.1f}" text-anchor="end" font-size="10.5" fill="{bcolor}">{esc(bname)} {bval:.{digits}f}</text>')
    # 折线
    for si, (name, vals) in enumerate(series):
        color = PALETTE[si % len(PALETTE)]
        pts = []
        for i, v in enumerate(vals):
            if v is not None:
                pts.append(f"{X(i):.1f},{Y(v):.1f}")
        if pts:
            out.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" points="{" ".join(pts)}"/>')
            last_v = vals[-1]
            if last_v is not None:
                out.append(f'<circle cx="{X(len(vals)-1):.1f}" cy="{Y(last_v):.1f}" r="3.2" fill="{color}"/>')
    out.append("</svg>")
    legend = ['<div class="chart-legend">']
    for si, (name, vals) in enumerate(series):
        color = PALETTE[si % len(PALETTE)]
        last = vals[-1] if vals and vals[-1] is not None else float("nan")
        legend.append(f'<span><i style="background:{color}"></i>{esc(name)} {last:.{digits}f}</span>')
    for _, bval, bcolor in (baselines or []):
        legend.append(f'<span><i style="background:{bcolor};height:0;border-top:2px dashed {bcolor}"></i>H2中枢 {bval:.{digits}f}</span>')
    legend.append("</div>")
    return f'<div class="view">{"".join(out)}</div>{"".join(legend)}'


def bar_chart(labels, values, title="", width=1080, height=230, color="#1d5fa8", unit="bp"):
    if not labels:
        return ""
    pl, pr, pt, pb = 52, 20, 26, 38
    iw, ih = width - pl - pr, height - pt - pb
    lo, hi = min(0, min(values)), max(0, max(values))
    span = max(hi - lo, 1e-6)
    margin = span * 0.12
    lo -= margin; hi += margin; span = hi - lo
    zero_y = pt + ih * (hi - 0) / span
    out = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{esc(title)}">']
    out.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#fbfdff"/>')
    out.append(f'<line x1="{pl}" y1="{zero_y:.1f}" x2="{width-pr}" y2="{zero_y:.1f}" stroke="#94a3b8" stroke-width="1"/>')
    bw = iw / len(labels) * 0.56
    for i, (lbl, v) in enumerate(zip(labels, values)):
        cx = pl + iw * (i + 0.5) / len(labels)
        y = pt + ih * (hi - v) / span
        top, h = min(y, zero_y), abs(y - zero_y)
        c = "#c0392b" if v > 0 else ("#0f8a5f" if v < 0 else color)
        out.append(f'<rect x="{cx-bw/2:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{max(h,1):.1f}" rx="2" fill="{c}" opacity="0.85"/>')
        ty = top - 5 if v >= 0 else top + h + 13
        out.append(f'<text x="{cx:.1f}" y="{ty:.1f}" text-anchor="middle" font-size="10.5" fill="#334155">{v:+.2f}</text>')
        out.append(f'<text x="{cx:.1f}" y="{height-12}" text-anchor="middle" font-size="10" fill="#64748b">{esc(lbl)}</text>')
    out.append("</svg>")
    return f'<div class="view">{"".join(out)}</div>'
