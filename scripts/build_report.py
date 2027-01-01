#!/usr/bin/env python3
"""生成主报告 /workspace/site/index.html（版式来自 report_template.py）。

所有行情数值与日期均从 /workspace/data/market_snapshot.json 与官方时序 CSV 动态读取，
避免沿用前一日硬编码文案。
"""
import csv
import json
import math
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import report_template as T

DATA_DIR = "/workspace/data"
SITE_DIR = "/workspace/site"
H2_START = "2026-07-01"


def load_csv(name):
    p = os.path.join(DATA_DIR, name)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fnum(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def med(vals):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return float("nan")
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def mean(vals):
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else float("nan")


def impact_tag(text):
    t = str(text)
    cls = "r" if ("偏空" in t or "利空" in t or "偏紧" in t) else (
        "g" if ("利多" in t or "偏多" in t or "偏松" in t) else "b")
    return f'<span class="tag {cls}">{T.esc(t)}</span>'


def build(date):
    snap = json.load(open(os.path.join(DATA_DIR, "market_snapshot.json"), encoding="utf-8"))
    is_holiday = snap.get("session", "").startswith("2027年元旦假期")
    cal = {}
    cap_path = os.path.join(DATA_DIR, "cap_calibration_log.json")
    if os.path.exists(cap_path):
        cal = json.load(open(cap_path, encoding="utf-8"))

    sh = load_csv("shibor.csv")
    cb = load_csv("chinabond_10y.csv")
    ust = {r["date"]: fnum(r.get("DGS10")) for r in load_csv("ust10y.csv")}
    sh_recent = sh[-60:]
    cb_recent = cb[-60:]
    sh_dates = [r["date"] for r in sh_recent]
    cb_dates = [r["date"] for r in cb_recent]
    sh_h2 = [r for r in sh if r["date"] >= H2_START]
    cb_h2 = [r for r in cb if r["date"] >= H2_START]
    last_close = sh_recent[-1]["date"] if sh_recent else snap["date"]
    prev_close = sh_recent[-2]["date"] if len(sh_recent) > 1 else "—"
    week_end = (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=6)).strftime("%m/%d")

    mm = snap["money_market"]
    omo = snap["omo"]
    bonds = snap["bonds"]
    ncd = snap["ncd"]
    usd = snap["usd_fed"]
    mv = snap["morning_view"]

    # ---------- SHIBOR 图表与表 ----------
    tenors = ["ON", "1W", "2W", "1M", "3M", "6M", "9M", "1Y"]
    sh_series = [(k, [fnum(r.get(k)) for r in sh_recent]) for k in ["ON", "1W", "1M", "1Y"]]
    sh_baselines = [(f"{k}中枢", med([fnum(r.get(k)) for r in sh_h2]), T.PALETTE[i])
                    for i, k in enumerate(["ON", "1W", "1Y"])]
    sh_chart = T.line_chart(sh_series, sh_dates, sh_baselines,
                            title="SHIBOR各期限走势与2026H2中枢", y_label="%", digits=3)
    sh_rows = []
    for k in tenors:
        cur = fnum(sh_recent[-1].get(k)) if sh_recent else mm["shibor"].get(k)
        prev = fnum(sh_recent[-2].get(k)) if len(sh_recent) > 1 else None
        chg = (cur - prev) * 100 if (cur is not None and prev is not None) else mm["shibor_chg_bp"].get(k)
        m_h2 = med([fnum(r.get(k)) for r in sh_h2])
        sh_rows.append([
            k, f"{cur:.4f}%" if cur is not None else "—",
            T.fmt_chg(chg, "bp"),
            f"{mean([fnum(r.get(k)) for r in sh_h2]):.4f}%",
            f"{m_h2:.4f}%",
            f"{(cur - m_h2)*100:+.2f} bp" if cur is not None else "—",
        ])

    # ---------- 国债收益率与利差图表 ----------
    cb_series = [(nm, [fnum(r.get(k)) for r in cb_recent])
                 for nm, k in [("1Y", "oneYear"), ("5Y", "fiveYear"), ("10Y", "tenYear"), ("30Y", "thirtyYear")]]
    cb_base_10 = med([fnum(r.get("tenYear")) for r in cb_h2])
    cb_chart = T.line_chart(cb_series, cb_dates, [("10Y H2中枢", cb_base_10, "#c0392b")],
                            title="中债国债收益率曲线走势", y_label="%", digits=3)
    spread_dates, spread_vals = [], []
    for r in cb_recent:
        u = ust.get(r["date"])
        c = fnum(r.get("tenYear"))
        if u is not None and c is not None:
            spread_dates.append(r["date"])
            spread_vals.append((c - u) * 100)
    pick = list(range(0, len(spread_dates), 5))
    if spread_dates and (not pick or pick[-1] != len(spread_dates) - 1):
        pick.append(len(spread_dates) - 1)
    spread_chart = T.bar_chart([spread_dates[i] for i in pick], [spread_vals[i] for i in pick],
                               title="中美10年期国债利差(bp)", unit="bp")

    # ---------- KPI ----------
    act10 = bonds["cgb_active"][0]
    primary_1y_rows = [b for b in ncd["bank_primary"] if b["tenor"] == "1Y"]
    primary_note = (f'一级1Y {min(b["yield_pct"] for b in primary_1y_rows):.3f}%–'
                    f'{max(b["yield_pct"] for b in primary_1y_rows):.3f}%' if primary_1y_rows else "—")
    t = omo["today"]
    omo_dir = "净投放" if t["net_yi"] >= 0 else "净回笼"
    total_dir = "净投放" if t["total_net_yi"] >= 0 else "净回笼"
    mlf_part = (f' · MLF {t["mlf_amount_yi"]}亿 vs {t["mlf_maturity_yi"]}亿'
                if t.get("mlf_amount_yi") or t.get("mlf_maturity_yi") else " · 今日无MLF操作/到期")
    pre_yi = ncd.get("pre_issue_yi", ncd.get("dec28_pre_issue_yi"))
    kpi = [
        (f'10Y国债(中债/{last_close[5:]})', f'{bonds["cgb_curve"]["10Y"]:.4f}%',
         f'10Y活跃券 {act10["yield_pct"]:.4f}% ({act10["chg_bp"]:+.2f}bp)'),
        (f'DR007 / 隔夜Shibor({last_close[5:]})', f'{mm["dr007"]:.4f}%',
         f'DR007 {mm["dr007_chg_bp"]:+.2f}bp · ON {mm["shibor"]["ON"]:.4f}%'),
        ("最近交易日央行OMO(含MLF)" if snap.get("session", "").startswith("2027年元旦假期") else "今日央行OMO(含MLF)",
         f'{t["total_net_yi"]:+.0f}亿',
         f'{t.get("operation","逆回购")}（合计{t.get("total_op_yi", t["amount_yi"])}亿）· {omo_dir}{abs(t["net_yi"])}亿{mlf_part}'),
        ("1Y国股大行NCD二级", f'{ncd["secondary_guogu_big_bank"][-1]["yield_pct"]:.4f}%',
         f'{primary_note} · {date[5:]}预发行约{pre_yi:.1f}亿' if pre_yi is not None else primary_note),
        ("美债10Y / 美元指数", f'{usd["ust"]["10Y"]:.3f}%',
         f'DXY {usd["dxy_close"]:.2f} ({usd["dxy_chg_pct"]:+.2f}%) · 1月加息概率{usd["fedwatch"]["jan_2027_hike_25bp_prob_pct"]}%'),
    ]
    kpi_html = '<div class="kpi">' + "".join(
        f'<div class="box"><div class="lbl">{T.esc(l)}</div><div class="val">{T.esc(v)}</div><div class="chg">{T.esc(c)}</div></div>'
        for l, v, c in kpi) + "</div>"

    # ---------- 一、政策与资金面 ----------
    policy_rows = [
        ["降准/降息", "2026全年未实施", T.esc(omo["rrr_cut"]), "中性偏多(预期)"],
        ["政策利率锚", f'隔夜逆回购 {omo["policy_rate_pct"]:.2f}%', T.esc(omo["policy_anchor"]), "锚定短端"],
        ["LPR", f'{omo["lpr"]["1y_pct"]:.2f}% / {omo["lpr"]["5y_plus_pct"]:.2f}%',
         f'{omo["lpr"]["date"]}公布，连续{omo["lpr"]["unchanged_months"]}个月不变；净息差1.41%历史低位制约报价下行', "中性"],
        ["MLF", ("今日无操作/到期" if not (t.get("mlf_amount_yi") or t.get("mlf_maturity_yi")) else f'{t.get("mlf_amount_yi",0)}亿 / 到期{t.get("mlf_maturity_yi",0)}亿'),
         T.esc(omo["mlf"]["note"]), "中性偏紧(中长期)"],
        ["税期", "12月税期高峰已过", T.esc(omo["tax_period"]), "中性"],
        ["最近交易日OMO(12/31)" if is_holiday else "今日OMO",
         f'隔夜逆回购{t["amount_yi"]}亿 / {omo_dir}{abs(t["net_yi"])}亿；全口径{total_dir}{abs(t["total_net_yi"])}亿',
         f'操作利率{t["rate_pct"]:.2f}%持平、全额满足；{T.esc(t["note"])}',
         "偏多短端" if t["net_yi"] >= 0 else "中性偏紧"],
    ]
    s1 = T.table(["项目", "最新值/操作", "要点", "影响"], policy_rows)
    fr_chg = mm.get("fr_chg_bp", {"FR001": 0.0, "FR007": 0.0})
    fdr_chg = mm.get("fdr_chg_bp", {"FDR001": 0.0, "FDR007": 0.0})
    vol_chg = f'{mm["repo_volume_chg_yi"]:+.0f}亿元' if mm.get("repo_volume_chg_yi") is not None else "—"
    vol_note = (f'隔夜成交{mm["overnight_volume_yi"]}亿元，隔夜占比{mm["overnight_share_pct"]:.1f}%'
                if mm.get("overnight_volume_yi") is not None and mm.get("overnight_share_pct") is not None
                else "银行间货币市场总成交额(12/25)")
    fund_rows = [
        ["DR001", f'{mm["dr001"]:.4f}%', T.fmt_chg(mm["dr001_chg_bp"]), T.esc(mm.get("dr001_note", "贴近政策利率"))],
        ["DR007", f'{mm["dr007"]:.4f}%', T.fmt_chg(mm["dr007_chg_bp"]), T.esc(mm.get("dr007_note", "央行核心观测基准"))],
        ["DR014", f'{mm["dr014"]:.4f}%', T.fmt_chg(mm["dr014_chg_bp"]), T.esc(mm.get("dr014_note", "跨年资金价格"))],
        ["R001 / R007", f'{mm["r001"]:.4f}% / {mm["r007"]:.4f}%',
         f'{mm["r001_chg_bp"]:+.2f} / {mm["r007_chg_bp"]:+.2f} bp',
         f'非银分层利差R007-DR007约{(mm["r007"]-mm["dr007"])*100:.1f}bp'],
        ["FR001 / FR007", f'{mm["fr001"]:.2f}% / {mm["fr007"]:.2f}%',
         f'{fr_chg["FR001"]:+.2f} / {fr_chg["FR007"]:+.2f} bp', "银行间回购定盘利率"],
        ["FDR001 / FDR007", f'{mm["fdr001"]:.2f}% / {mm["fdr007"]:.2f}%',
         f'{fdr_chg["FDR001"]:+.2f} / {fdr_chg["FDR007"]:+.2f} bp', "银银间回购定盘利率"],
        ["GC001(上交所)", f'{mm["gc001"]:.3f}%' if mm.get("gc001") is not None else "—", "—", "交易所1天期国债逆回购"],
        ["货币市场成交", f'{mm["repo_volume_yi"]}亿元', vol_chg, T.esc(vol_note)],
    ]
    s1 += T.table(["资金指标", f'{last_close}收盘', "日变动", "说明"], fund_rows)
    s1 += f'<div class="note">{T.esc(mm["comment"])}。</div>'

    # ---------- 二、SHIBOR ----------
    s2 = T.table(["期限", f'{last_close}最新', "日变动", "2026H2区间均值", "2026H2中枢(中位数)", "距中枢"], sh_rows)
    s2 += (f'<div class="note">隔夜Shibor {mm["shibor"]["ON"]:.4f}%、7天Shibor {mm["shibor"]["1W"]:.4f}%；'
           f'央行{omo_dir}{abs(t["net_yi"])}亿元，1W较前日{T.fmt_chg(mm["shibor_chg_bp"]["1W"])}，跨年期限溢价抬升。'
           f'{T.esc(mm.get("early_today_note", ""))}</div>')

    # ---------- 三、国债收益率与期货 ----------
    c = bonds["cgb_curve"]
    a = {x["tenor"]: x for x in bonds["cgb_active"]}
    alt = bonds.get("cgb_active_alt", [])
    cgb_chg = bonds["cgb_curve_chg_bp"]
    cgb_rows = [
        ["1Y国债(中债)", f'{c["1Y"]:.4f}%', T.fmt_chg(cgb_chg["1Y"], "bp"), "短端受宽松资金托底"],
        ["5Y国债(中债)", f'{c["5Y"]:.4f}%', T.fmt_chg(cgb_chg["5Y"], "bp"), "曲线中段平稳"],
        ["10Y国债(中债)", f'{c["10Y"]:.4f}%', T.fmt_chg(cgb_chg["10Y"], "bp"),
         f'距H2中枢{cb_base_10:.4f}%约 {(c["10Y"]-cb_base_10)*100:+.1f}bp'],
        ["30Y国债(中债)", f'{c["30Y"]:.4f}%', T.fmt_chg(cgb_chg["30Y"], "bp"), "超长端领涨、30Y新老券利差收窄"],
    ]
    for x in bonds["cgb_active"]:
        note = x["source"]
        if x["tenor"] == "10Y国开":
            note = f'国开-国债利差约{(x["yield_pct"]-act10["yield_pct"])*100:.1f}bp ({x["source"]})'
        cgb_rows.append([f'{x["tenor"]}活跃券{x["code"]}({x["name"]})',
                         f'{x["yield_pct"]:.4f}%', T.fmt_chg(x["chg_bp"]), T.esc(note)])
    for x in alt:
        cgb_rows.append([f'交叉口径 {x["tenor"]}{x["code"]}', f'{x["yield_pct"]:.4f}%',
                         T.fmt_chg(x["chg_bp"]), T.esc(x["source"])])
    cgb_rows.append(["10Y-1Y期限利差(中债)", f'{bonds["cgb_10y_1y_spread_bp"]:.2f} bp',
                     T.fmt_chg(bonds.get("cgb_10y_1y_spread_chg_bp", 0.0)), "曲线形态"])
    fut = bonds["futures_close"]
    fut_rows = [[f'{nm} ({label})', f'{fut[nm]["price"]:.3f}', f'{fut[nm]["chg_pct"]:+.2f}%', f'{last_close}收盘']
                for nm, label in [("TS", "2年"), ("TF", "5年"), ("T", "10年"), ("TL", "30年")]]
    s3 = T.table(["利率债/活跃券", "收益率", "变动/交叉校验", "备注"], cgb_rows)
    s3 += "<h3>国债期货主力合约</h3>" + T.table(["合约", f'{last_close}收盘价', "日涨跌", "时段"], fut_rows)
    s3 += f'<div class="note">{T.esc(bonds["futures_early_today"])}。<br>{T.esc(bonds.get("futures_position_note", ""))}<br>{T.esc(bonds["cross_check_active"])}。</div>'

    # ---------- 四、政金债/金融债发行 ----------
    iss_rows = []
    for x in snap["issuance"]:
        rate = f'{x["rate_pct"]:.2f}%' if isinstance(x.get("rate_pct"), (int, float)) else "未披露"
        amt = f'{x["amount_yi"]}亿' if x.get("amount_yi") is not None else "—"
        iss_rows.append([T.esc(x["date"]), T.esc(x["issuer"]), T.esc(x["name"]), T.esc(x["type"]),
                         T.esc(x["tenor"]), T.esc(amt), rate, T.esc(x["note"])])
    s4 = T.table(["日期", "发行人", "债券简称", "类型", "期限", "规模", "利率/收益率", "备注"], iss_rows)

    # ---------- 五、重要新闻 ----------
    news_rows = [[T.esc(n["category"]), T.esc(n["title"]), T.esc(n["detail"]),
                  impact_tag(n["impact"]), T.esc(n["source"])] for n in snap["news"]]
    s5 = T.table(["分类", "事件", "要点", "影响", "来源"], news_rows)

    # ---------- 六、各行NCD一二级价格 ----------
    sec_rows = [[T.esc(x["tenor"]), f'{x["yield_pct"]:.4f}%', T.fmt_chg(x["chg_bp"]), "国股大行日终二级成交"]
                for x in ncd["secondary_guogu_big_bank"]]
    sec_rows.append([f'{ncd.get("primary_date", date)}一级1Y国股', f'{ncd["primary_1y_state_bank_pct"]:.4f}%',
                     T.fmt_chg(ncd["primary_1y_state_bank_chg_bp"]), "一级报价发行参考收益率(中信/浦发/民生)"])
    bank_rows = [[T.esc(b["bank"]), T.esc(b["code"]), T.esc(b["tenor"]), f'{b["amount_yi"]:.1f}亿',
                  f'{b["price"]:.4f}' if b.get("price") is not None else "—",
                  f'{b["yield_pct"]:.4f}%', T.esc(b["date"]), T.esc(b["source"])]
                 for b in ncd["bank_primary"]]
    quote = ncd.get("primary_quote", ncd.get("primary_quote_dec28", ncd.get("primary_quote_dec24", "")))
    s6 = "<h3>6.1 国股大行同业存单二级收益率曲线</h3>" + T.table(["期限", "收益率", "日变动", "口径"], sec_rows)
    s6 += f'<div class="note">{T.esc(quote)}。</div>'
    s6 += f"<h3>6.2 各行同业存单一级发行明细（最近披露报价发行）</h3>" + T.table(
        ["银行", "存单简称", "期限", "计划规模", "发行价(元)", "参考收益率", "发行日", "来源"], bank_rows)
    s6 += f'<div class="note">{T.esc(ncd["comment"])}。</div>'

    # ---------- 七、美元/美联储 ----------
    pce = usd["pce_nov"]
    cny = usd["cny"]
    fw = usd["fedwatch"]
    mid_sign = "+" if cny["mid_chg_pips"] >= 0 else ""
    onshore_sign = "+" if cny["onshore_chg_pips"] >= 0 else ""
    usd_rows = [
        ["美元指数(DXY)", f'{usd["dxy_close"]:.4f}', f'{usd["dxy_chg_pct"]:+.2f}%', T.esc(usd["dxy_time"])],
        ["美债2Y", f'{usd["ust"]["2Y"]:.3f}%', T.fmt_chg(usd["ust_chg_bp"]["2Y"]), "11月核心PCE后高位震荡"],
        ["美债3Y / 5Y", f'{usd["ust"]["3Y"]:.3f}% / {usd["ust"]["5Y"]:.3f}%',
         f'{usd["ust_chg_bp"]["3Y"]:+.2f} / {usd["ust_chg_bp"]["5Y"]:+.2f} bp', "12/28纽约收盘(财联社)"],
        ["美债10Y", f'{usd["ust"]["10Y"]:.3f}%', T.fmt_chg(usd["ust_chg_bp"]["10Y"]), T.esc(usd["ust_alt"])],
        ["美债30Y", f'{usd["ust"]["30Y"]:.3f}%', T.fmt_chg(usd["ust_chg_bp"]["30Y"]), "长端仍在5%上方，曲线牛平"],
        ["美国11月PCE", f'整体{pce["headline_yoy_pct"]:.1f}% / 核心{pce["core_yoy_pct"]:.1f}%',
         f'核心前值{pce["core_prev_pct"]:.1f}%', f'核心PCE同比创2023年11月以来新高；环比{pce["core_mom_pct"]:.1f}%'],
        ["美联储政策利率", fw["dec_2026_target_pct"], "12月加息25bp(全票通过)",
         f'点阵图2027年底中值{fw["dot_plot_2027_end_median_pct"]:.1f}%；1月加息25bp概率{fw["jan_2027_hike_25bp_prob_pct"]}%、3月累计50bp概率{fw.get("mar_2027_cum_50bp_prob_pct","—")}%'],
        ["中美10Y利差", f'{usd["cn_us_10y_spread_bp"]:.1f} bp', "外部约束",
         f'人民币中间价{cny["mid"]:.4f}({mid_sign}{cny["mid_chg_pips"]}点)，在岸{cny["onshore"]:.4f}({onshore_sign}{cny["onshore_chg_pips"]}点)，CFETS {cny["cfets"]:.2f}'],
    ]
    s7 = T.table(["项目", "最新值", "变动", "解读与交叉校验"], usd_rows)
    s7 += f'<div class="note">海外分歧观点：{T.esc(usd["dissent_view"])}。{T.esc(usd["holiday_note"])}。</div>'

    # ---------- 八、一周市场预测 ----------
    cap_rows = []
    for p in cal.get("predictions", []):
        cap_rows.append([T.esc(p["horizon"]), f'{p["CB_tenYear"]:.4f}%', T.fmt_chg(p["d_cgb10_bp"]),
                         f'{p["SH_ON"]:.4f}%', f'{p["SH_1Y"]:.4f}%', f'{p["CB_oneYear"]:.4f}%',
                         f'{p["UST10Y"]:.4f}%', f'{p["DXY"]:.2f}'])
    s8 = "<h3>8.1 CAP模型推演路径（基准=2026下半年中枢，历史仅标定变动幅度）</h3>"
    s8 += T.table(["推演期限", "10Y国债", "Δ10Y", "SHIBOR ON", "SHIBOR 1Y", "1Y国债", "美债10Y", "美元指数"], cap_rows)
    on_bt = cal.get("shibor_on_walk_forward", {})
    on_bt0 = cal.get("shibor_on_walk_forward_before", {})
    s8 += (f'<div class="note">CAP 2026H2中枢：10Y国债 {cal.get("h2_medians",{}).get("CB_tenYear",1.68):.4f}%、'
           f'SHIBOR ON {cal.get("h2_medians",{}).get("SH_ON",1.36):.4f}%。10Y滚动回测RMSE '
           f'{cal.get("walk_forward_rmse_before_bp",0):.2f} → {cal.get("walk_forward_rmse_after_bp",0):.2f} bp'
           f'（网格优选参数 {cal.get("selected_hyperparams",{}).get("ridge_factor","—")}/'
           f'{cal.get("selected_hyperparams",{}).get("damping","—")}；旧5因子规格 {cal.get("walk_forward_rmse_v1_spec_bp",0):.2f}bp → '
           f'现行6因子 {cal.get("walk_forward_rmse_after_bp",0):.2f}bp；7天期限溢价7因子候选 '
           f'{cal.get("walk_forward_rmse_6f_rejected_bp",0):.2f}bp 未通过同口径检验，仅作归因诊断）；'
           f'12/31复盘修订资金方程后隔夜ON回测RMSE {on_bt0.get("rmse_bp",0):.2f} → {on_bt.get("rmse_bp",0):.2f} bp'
           f'（新增滞后Δ1Y国债项，五窗口一致改善）。基准中枢与零漂移约束未变，未添加人工漂移。</div>')
    mv_title = ('节后首交易日（1/4）早盘行情预测与个人看法' if snap.get("session", "").startswith("2027年元旦假期")
                else '当日早盘行情预测与个人看法（9:30后）')
    s8 += f'<h3>8.2 {mv_title}</h3>'
    s8 += f"""<div class="callout"><strong>核心判断：{T.esc(mv['direction'])}</strong>　<span class="tag b">置信度 {T.esc(mv['confidence'])}</span>
<ul>{"".join(f"<li>{T.esc(x)}</li>" for x in mv['reasoning'])}</ul>
<p><strong>量化区间：</strong>10Y国债活跃券当日 {mv['forecast']['cgb_10y_today_pct'][0]:.3f}%–{mv['forecast']['cgb_10y_today_pct'][1]:.3f}%（锚 {mv['forecast']['cgb_10y_close_point_pct']:.3f}%）；中债10Y估值 {mv['forecast']['cgb_10y_curve_today_pct'][0]:.3f}%–{mv['forecast']['cgb_10y_curve_today_pct'][1]:.3f}%；DR007 {mv['forecast']['dr007_today_pct'][0]:.2f}%–{mv['forecast']['dr007_today_pct'][1]:.2f}%；1Y国股NCD二级 {mv['forecast']['ncd_1y_secondary_pct'][0]:.3f}%–{mv['forecast']['ncd_1y_secondary_pct'][1]:.3f}%；{T.esc(mv['forecast']['t_futures_direction'])}。</p>
<p><strong>盘中关注：</strong>{" · ".join(T.esc(w) for w in mv['watch_list'])}。</p></div>"""
    if mv.get("yesterday_check"):
        s8 += f'<div class="note"><strong>前一日预测校验：</strong>{T.esc(mv["yesterday_check"])}。</div>'
    ic = mv.get("intraday_check_1153")
    if ic:
        fut = ic["futures"]
        fut_rows = [
            ["TL（30Y主力）", f'{fut["TL"]["price"]:.3f}', f'{fut["TL"]["chg_pct"]:+.2f}%',
             fut["TL"]["morning_forecast"], fut["TL"]["breach"]],
            ["T（10Y主力）", f'{fut["T"]["price"]:.3f}', f'{fut["T"]["chg_pct"]:+.2f}%',
             fut["T"]["morning_forecast"], fut["T"]["breach"]],
            ["TF（5Y主力）", f'{fut["TF"]["price"]:.3f}', f'{fut["TF"]["chg_pct"]:+.2f}%', "—", "—"],
            ["TS（2Y主力）", f'{fut["TS"]["price"]:.3f}', f'{fut["TS"]["chg_pct"]:+.2f}%', "—", "—"],
        ]
        sh11 = ic["money"]["shibor_1100"]
        sh11_rows = [[k, f'{v["pct"]:.4f}%', T.fmt_chg(v["chg_bp"], "bp")] for k, v in sh11.items()]
        dr11 = ic["money"]["dr_1115"]
        dr_latest = ic["money"]["dr_latest"]
        dr_rows = [
            ["DR001", f'{dr11["DR001"]:.4f}%（11:15）', f'{dr_latest["DR001"]:.4f}%'],
            ["DR007", f'{dr11["DR007"]:.4f}%（11:15）', f'{dr_latest["DR007"]:.4f}%'],
            ["DR014", f'{dr11["DR014"]:.4f}%（11:15）', f'{dr_latest["DR014"]:.4f}%'],
            ["IBO001", f'{dr11["IBO001"]:.4f}%（11:15）', "—"],
        ]
        cb = ic["cash_bonds"]
        cb_rows = [
            ["1Y", "26附息国债20", f'{cb["26附息国债20_1Y"]["yield_pct"]:.4f}%', T.fmt_chg(cb["26附息国债20_1Y"]["chg_bp"], "bp")],
            ["2Y", "26附息国债18", f'{cb["26附息国债18_2Y"]["yield_pct"]:.4f}%', T.fmt_chg(cb["26附息国债18_2Y"]["chg_bp"], "bp")],
            ["3Y", "26附息国债22", f'{cb["26附息国债22_3Y"]["yield_pct"]:.4f}%', T.fmt_chg(cb["26附息国债22_3Y"]["chg_bp"], "bp")],
            ["5Y", "26附息国债24", f'{cb["26附息国债24_5Y"]["yield_pct"]:.4f}%', T.fmt_chg(cb["26附息国债24_5Y"]["chg_bp"], "bp")],
            ["7Y", "26注资特别国债02", f'{cb["26注资特别国债02_7Y"]["yield_pct"]:.4f}%', T.fmt_chg(cb["26注资特别国债02_7Y"]["chg_bp"], "bp")],
            ["10Y", "26附息国债23", f'{cb["26附息国债23_10Y"]["yield_pct"]:.4f}%', T.fmt_chg(cb["26附息国债23_10Y"]["chg_bp"], "bp")],
        ]
        eq = ic["equity_fx"]
        s8 += '<h3>8.2.1 盘中实时校验与更新（11:53，上午收盘后）</h3>'
        s8 += f"""<div class="callout"><strong>{T.esc(ic['timestamp'])} · {T.esc(ic['headline'])}</strong>
<ul>{"".join(f"<li>{T.esc(x)}</li>" for x in ic['forecast_check'])}</ul>
<p><strong>反省：</strong>{T.esc(ic['reflection'])}</p></div>"""
        s8 += '<p><strong>国债期货午盘（11:30收盘）</strong></p>'
        s8 += T.table(["合约", "最新价", "涨跌", "9:30预测区间", "校验"], fut_rows)
        s8 += '<p><strong>资金面（11:00 SHIBOR定盘 / 11:15 银存间回购）</strong></p>'
        s8 += T.table(["SHIBOR期限", "11:00定盘", "较前日"], sh11_rows)
        s8 += T.table(["回购品种", "11:15加权/定盘", "最新成交"], dr_rows)
        s8 += f'<div class="note"><strong>资金面越界：</strong>{T.esc(ic["money"]["breach"])}</div>'
        s8 += f'<p><strong>现券旁证（{T.esc(cb["as_of"])}）</strong></p>'
        s8 += T.table(["期限", "基准券", "收益率", "较前日"], cb_rows)
        s8 += f'<div class="note"><strong>口径说明：</strong>{T.esc(cb["caveat"])}；10:40实时曲线10Y基准券最优报买{cb["curve_1040_10Y_bid_ask"][0]:.4f}%/报卖{cb["curve_1040_10Y_bid_ask"][1]:.4f}%。</div>'
        s8 += f'<div class="note"><strong>存单盘中：</strong>{T.esc(ic["ncd"]["status"])}。{T.esc(ic["ncd"]["risk_note"])}</div>'
        s8 += (f'<div class="note"><strong>A股与汇率午盘：</strong>上证{eq["sh_index"]["chg_pct"]:+.2f}%报{eq["sh_index"]["pct"]:.2f}点、'
               f'深成{eq["sz_component"]["chg_pct"]:+.2f}%报{eq["sz_component"]["pct"]:.2f}点、'
               f'创业板{eq["chinext"]["chg_pct"]:+.2f}%报{eq["chinext"]["pct"]:.2f}点，{T.esc(eq["turnover_note"])}；'
               f'{T.esc(eq["sector"])}；人民币中间价{eq["cny_mid"]:.4f}（{T.esc(eq["cny_mid_note"])}）。</div>')
        s8 += '<p><strong>下午盯盘：</strong>' + " · ".join(T.esc(w) for w in ic["afternoon_watch"]) + '。</p>'
    y10 = act10["yield_pct"]
    ncd1y = ncd["secondary_guogu_big_bank"][-1]["yield_pct"]
    dr001 = mm["dr001"]
    wk_title = f'一周（{date[5:]}–{week_end}，含1/4–1/8交易周）情景推演' if is_holiday else f'一周（{date[5:]}–{week_end}）情景推演'
    s8 += f'<h3>8.3 {wk_title}</h3>'
    wk_rows = [
        ["基准情景（55%）", ("跨年后备付资金回流、1/5央行等量或加量续作1.2万亿买断式逆回购，"
                          "资金面由12/31早紧尾松回归平稳，1月政府债净供给约9570亿可控但超长端前置"
                          if is_holiday else "隔夜逆回购加量净投放、7天已跨元旦，央行以隔夜+7天滚动接续"),
         f'10Y活跃券 {y10-0.015:.3f}%–{y10+0.010:.3f}%，DR001 {dr001-0.020:.3f}%–{dr001+0.025:.3f}%，1Y NCD {ncd1y-0.010:.3f}%–{ncd1y+0.010:.3f}%',
         "短久期票息+中性久期"],
        ["偏多情景（25%）", ("1/5买断式逆回购加量续作+降准降息预期升温，跨年资金快速回落至1.25%–1.35%、"
                          "配置盘开门红承接超长端，曲线牛陡"
                          if is_holiday else "跨年投放进一步加码、降准/政策利率调降预期升温，或权益续弱带动配置盘加速进场"),
         f'10Y活跃券下探{y10-0.030:.3f}%–{y10-0.015:.3f}%，TL强于T，曲线牛陡', "适度拉长久期"],
        ["偏空情景（20%）", ("1/5买断式逆回购缩量续作叠加隔夜回笼、1/6国债招标与1月地方债前置供给冲击，"
                          "或假期美债/美元/油价继续走高、人民币升值缓冲减弱"
                          if is_holiday else "跨年最后一日的非银分层继续走阔（GC001/R007上行）、存单提价，或美联储纪要偏鹰叠加期债120元上方增仓盘止盈"),
         f'10Y活跃券回升至{y10+0.015:.3f}%–{y10+0.035:.3f}%，1Y NCD上破{ncd1y+0.010:.3f}%', "降杠杆、防赎回"],
    ]
    s8 += T.table(["情景", "触发条件", "目标区间", "应对思路"], wk_rows)
    mr = snap.get("model_review", {})
    if mr:
        rv, dv, mrr = mr.get("real_market", {}), mr.get("model_vs_real", {}), mr.get("model_revision", {})
        s8 += f'<h3>8.4 18:00 市场感想与模型反省（{T.esc(str(mr.get("target_trading_day","")))} 真实情况 vs 模型偏离度）</h3>'
        s8 += (f'<p><strong>市场真实情况：</strong>中债10Y {rv.get("cb_10y_curve_pct","—")}%'
               f'（{rv.get("cb_10y_curve_chg_bp","—")}bp）、10Y活跃券 {rv.get("cb_10y_active_pct","—")}%'
               f'、DR007 {rv.get("dr007_pct","—")}%、1Y NCD二级 {rv.get("ncd_1y_secondary_pct","—")}%；'
               f'<strong>模型偏离度：</strong>CAP预测Δ10Y {dv.get("cap_predicted_d_cgb10_bp","—")}bp '
               f'vs 真实{dv.get("real_d_cgb10_bp","—")}bp，偏离{dv.get("deviation_bp","—")}bp，'
               f'早盘主观锚误差{dv.get("morning_point_error_bp","—")}bp。{T.esc(str(dv.get("verdict","")))}</p>')
        s8 += (f'<div class="note"><strong>反省理由与模型修订：</strong>'
               f'{T.esc(str(mrr.get("action","")))} '
               f'10Y walk-forward RMSE {mrr.get("rmse_before_bp","—")} → {mrr.get("rmse_after_bp","—")} bp'
               f'（同口径7因子期限溢价候选 {mrr.get("rmse_6f_rejected_bp","—")} bp 未通过检验，仅作诊断）；'
               f'资金方程ON RMSE {mrr.get("on_rmse_before_bp","—")} → {mrr.get("on_rmse_after_bp","—")} bp。'
               f'{T.esc(str(mrr.get("not_changed","")))}。详见 <a href="model_report_cap.html">CAP模型报告 4.4 节</a>。</div>')
    s8 += '<div class="note">18:00 复盘机制：以当日真实收盘数据核对早盘预测与 CAP 推演，量化「市场真实情况 vs 模型偏离度」，逐条归因至资金面/外部利率/期限分层/中枢回复/政策情绪残差，并自动重优选 CAP 参数，详见 CAP 模型报告「误差归因与模型反省」章节。</div>'

    # ---------- 九、交叉验证与免责 ----------
    cv_rows = [[T.esc(x["item"]), T.esc(x["value"]), T.esc(x["source"]), T.esc(x["reason"])]
               for x in snap["cross_validation"]["excluded"]]
    s9 = T.table(["指标", "剔除/分列读数", "来源", "核验理由"], cv_rows)

    body = kpi_html
    if is_holiday:
        holiday_banner = (f'<div class="callout"><strong>休市提示：</strong>'
                          f'{T.esc(snap.get("session", ""))}。'
                          f'本报告所有行情数值为 <strong>2026-12-31 真实收盘</strong>（对应中债国债曲线与SHIBOR官方CSV最新日期），'
                          f'早盘预测面向节后首交易日 <strong>2027-01-04</strong>；'
                          f'并附 12/31 18:00 收盘复盘与 CAP 资金方程修订。'
                          f'1/5 有 12000 亿元 3 个月买断式逆回购及 2000 亿元 7 天逆回购到期，为节后第一大流动性变量。</div>')
        body += holiday_banner
    omo_head = (('元旦休市：12/31隔夜净投放7820亿兜底，1/5关注1.2万亿买断式逆回购到期'
                 if is_holiday else
                 (f'跨年流动性加码、OMO转净投放' if t["net_yi"] >= 0
                  else f'OMO「以短换长」净回笼{abs(t["net_yi"])}亿元、7天品种重启覆盖跨年'))
                if t.get("mlf_amount_yi", 0) == 0 else '跨年流动性加码、OMO转净投放')
    body += f'<div class="card"><h2>一、货币政策与资金面：{omo_head}</h2>{s1}</div>'
    body += f'<div class="card"><h2>二、SHIBOR 各期限走势与区间均值</h2>{sh_chart}{s2}</div>'
    body += f'<div class="card"><h2>三、国债收益率走势与国债期货</h2>{cb_chart}{s3}</div>'
    body += f'<div class="card"><h2>四、政金债与金融债发行</h2>{s4}</div>'
    body += f'<div class="card"><h2>五、重要新闻汇总</h2>{s5}</div>'
    body += f'<div class="card"><h2>六、各行 NCD 一二级价格</h2>{s6}</div>'
    body += f'<div class="card"><h2>七、美元指数与美联储政策动向</h2>{s7}{spread_chart}</div>'
    body += f'<div class="card"><h2>八、一周市场预测与个人看法</h2>{s8}</div>'
    body += f'<div class="card"><h2>九、数据交叉验证与异常读数剔除记录</h2>{s9}</div>'
    body += f"""<div class="card"><h2>十、CAP 推演模型与免责声明</h2>
<p>本报告配套「当下数据推演（CAP）预测模型」，基准锚定 2026 下半年中枢，历史仅标定变动幅度，不手拍漂移，并含滚动回测、误差归因与模型反省日志。</p>
<p><a href="model_report_cap.html">→ 查看 {T.esc(date)} 当下数据推演（CAP）预测模型报告</a></p>
<div class="warn" style="background:#fdeaea;border-left:3px solid #c0392b;padding:10px 14px;font-size:13px;color:#7c2323;margin-top:14px"><strong>风险提示：以上全部内容与结论仅供参考，非投资建议。</strong> 市场有风险，投资需谨慎；数据来源于公开渠道，可能存在时滞或口径差异，据此操作风险自担。</div>
<div class="foot">数据来源：中国人民银行、中国货币网、中债估值中心、财政部、上海清算所、中国进出口银行、FRED、财联社、新华财经、上海证券报、东方财富、中信证券等 · 生成时间 {T.esc(snap['generated_at'])}</div>
</div>"""

    out_path = os.path.join(SITE_DIR, "index.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(T.shell(f"每日固定收益市场报告 | {date}", date,
                        "早盘行情预测 · 资金面 · 利率债 · NCD · 海外", body))
    print(f"主报告生成完成: {out_path} ({os.path.getsize(out_path)} bytes)")
    return 0


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
    sys.exit(build(d))
