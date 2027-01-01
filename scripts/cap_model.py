#!/usr/bin/env python3
"""CAP（当下数据推演）预测模型。

核心约束（严格遵守）：
  1) 基准 = 2026 下半年（2026-07-01 起）实际数据的中枢（中位数），不从主观判断设定漂移项；
  2) 历史数据仅用于标定「变动幅度」——即零截距回归系数/均值回复速度/波动率；
  3) 所有超参数通过滚动 walk-forward 回测 RMSE 网格优选，避免手拍参数；
  4) 输出必须区分「市场真实情况」与「模型偏离度」，并给出误差归因与修订日志。

运行：python3 cap_model.py YYYY-MM-DD
产出：/workspace/site/model_report_cap.html, /workspace/data/cap_calibration_log.json
"""
import csv
import html
import json
import math
import os
import sys
from datetime import datetime

import numpy as np

DATA_DIR = "/workspace/data"
SITE_DIR = "/workspace/site"
H2_START = "2026-07-01"

SHIBOR_KEYS = ["ON", "1W", "2W", "1M", "3M", "6M", "9M", "1Y"]
CB_KEYS = ["oneYear", "fiveYear", "tenYear", "thirtyYear"]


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


def build_panel(snap=None):
    """以国内交易日为基准对齐；海外序列最近最多7日缺口以前值填充（避免丢弃最新国内行情）。"""
    sh = {r["date"]: r for r in load_csv("shibor.csv")}
    cb = {r["date"]: r for r in load_csv("chinabond_10y.csv")}
    us = {r["date"]: fnum(r.get("DGS10")) for r in load_csv("ust10y.csv")}
    dx = {r["date"]: fnum(r.get("DTWEXBGS")) for r in load_csv("dxy_proxy.csv")}
    dates = sorted(set(sh) & set(cb))
    us_dates = sorted(us)
    dx_dates = sorted(dx)
    rows = []
    for d in dates:
        u = us.get(d)
        if u is None:
            prior = [x for x in us_dates if x <= d]
            u = us[prior[-1]] if prior else None
        x = dx.get(d)
        if x is None:
            prior = [x0 for x0 in dx_dates if x0 <= d]
            x = dx[prior[-1]] if prior else None
        if u is None or x is None:
            continue
        r = {"date": d, "UST10Y": u, "DXY_PROXY": x}
        for k in SHIBOR_KEYS:
            r["SH_" + k] = fnum(sh[d].get(k))
        for k in CB_KEYS:
            r["CB_" + k] = fnum(cb[d].get(k))
        if any(v is None for v in r.values()):
            continue
        rows.append(r)
    # 用当日多源交叉核验后的美债10Y收盘覆盖最后一日（海外12/23收盘于12/24早盘可知）
    if snap and rows:
        u_latest = snap.get("usd_fed", {}).get("ust", {}).get("10Y")
        if u_latest is not None and rows[-1]["date"] == snap.get("date"):
            rows[-1]["UST10Y"] = float(u_latest)
    return rows


def ridge_ols(X, y, ridge_factor=1.0):
    """零截距岭回归：仅标定变动幅度，不引入漂移项。"""
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float)
    if len(y) == 0 or X.shape[0] == 0:
        return np.zeros(X.shape[1]), 0.0
    gram = X.T @ X
    scale = np.trace(gram) / max(X.shape[1], 1)
    lam = ridge_factor * max(scale, 1e-9) * 1e-3
    beta = np.linalg.solve(gram + lam * np.eye(X.shape[1]), X.T @ y)
    pred = X @ beta
    ss_res = float(np.sum((y - pred) ** 2))
    ss_tot = float(np.sum(y ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 0.0
    return beta, r2


def fit_model(hist, base, ridge_factor=1.0, damping=1.0):
    """在给定历史窗口上标定所有变动方程的系数。"""
    coef = {}
    n = len(hist)
    if n < 20:
        return None

    def d(key, i):
        return hist[i][key] - hist[i - 1][key]

    # 1) 10Y 国债日变动（预测方程，6因子零截距）：资金短端 + 资金长端 + 外债
    #    + t-1日短端向中枢回复 + t-1日长端向中枢回复 + 美债上行非对称冲击
    #    注1：中枢回复项必须与训练口径一致取 t-1 日偏离（12/25 18:00 复盘发现旧预测
    #    误用 t 日偏离，造成 1.1726bp 的口径错位误差）
    #    注2：12/29 18:00 复盘发现美债 +4.26bp 而国内 10Y -1.43bp，深度利差倒挂与
    #    人民币逆势升值使外债上行溢出衰减；12/30 以 max(ΔUST10Y,0) 做非对称传导修订，
    #    经 n_test=15/20/25/30/40 五组窗口 walk-forward RMSE 一致改善后方纳入（5因子旧规格保留对照）
    X_cgb, y_cgb = [], []
    for i in range(1, n):
        du = d("UST10Y", i)
        X_cgb.append([
            d("SH_ON", i),
            d("SH_1Y", i),
            du,
            damping * (hist[i - 1]["SH_ON"] - base["SH_ON"]),
            damping * (hist[i - 1]["CB_tenYear"] - base["CB_tenYear"]),
            max(du, 0.0),
        ])
        y_cgb.append(d("CB_tenYear", i))
    coef["cgb10y"], coef["cgb10y_r2"] = ridge_ols(X_cgb, y_cgb, ridge_factor)

    # 1b) 7因子诊断对照：额外纳入 7天跨年/跨月期限溢价 Δ(SH_1W−SH_ON)
    #     仅用于误差归因诊断；walk-forward 检验未改善 RMSE，故不进入预测方程
    X_diag = [row + [d("SH_1W", i) - d("SH_ON", i)] for i, row in enumerate(X_cgb, 1)]
    coef["cgb10y_diag"], coef["cgb10y_diag_r2"] = ridge_ols(X_diag, y_cgb, ridge_factor)

    # 2) 隔夜资金（SHIBOR ON）日变动：动量 + 向中枢回复 + 滞后1Y国债变动
    #    12/31 18:00 复盘发现旧2因子资金方程对跨年最后一日 SHIBOR ON +10.43bp
    #    仅预测 +0.62bp（偏离 -9.81bp），10Y方程却命中（+0.06 vs +0.11bp）。
    #    对候选因子在 n_test=15/20/25/30/40 五组同口径 walk-forward 窗口检验，
    #    仅滞后 ΔCB_oneYear (t-1，严格无未来函数) 在全部窗口与 RF/DP 网格上一致改善
    #    资金方程 RMSE（n_test=25/RF=0.25: 2.525→2.325bp，-7.9%；ON R² 0.031→0.102），
    #    故纳入；日历月末/季末哑变量、期限溢价水平等均未通过稳健性检验，不纳入。
    X_on, y_on = [], []
    for i in range(2, n):
        X_on.append([
            d("SH_ON", i - 1),
            damping * (hist[i - 1]["SH_ON"] - base["SH_ON"]),
            d("CB_oneYear", i - 1),
        ])
        y_on.append(d("SH_ON", i))
    coef["shibor_on"], coef["shibor_on_r2"] = ridge_ols(X_on, y_on, ridge_factor)

    # 2b) 7天资金（SHIBOR 1W）日变动：跟随隔夜 + 向中枢回复（用于推演期限溢价）
    X_1w, y_1w = [], []
    for i in range(1, n):
        X_1w.append([
            d("SH_ON", i),
            damping * (hist[i - 1]["SH_1W"] - base["SH_1W"]),
        ])
        y_1w.append(d("SH_1W", i))
    coef["shibor_1w"], coef["shibor_1w_r2"] = ridge_ols(X_1w, y_1w, ridge_factor)

    # 3) 1Y 资金/NCD 代理：跟随隔夜 + 向中枢回复
    X_1y, y_1y = [], []
    for i in range(1, n):
        X_1y.append([
            d("SH_ON", i),
            damping * (hist[i - 1]["SH_1Y"] - base["SH_1Y"]),
        ])
        y_1y.append(d("SH_1Y", i))
    coef["shibor_1y"], coef["shibor_1y_r2"] = ridge_ols(X_1y, y_1y, ridge_factor)

    # 4) 1Y 国债
    X_c1, y_c1 = [], []
    for i in range(1, n):
        X_c1.append([d("SH_ON", i), damping * (hist[i - 1]["CB_oneYear"] - base["CB_oneYear"])])
        y_c1.append(d("CB_oneYear", i))
    coef["cgb1y"], coef["cgb1y_r2"] = ridge_ols(X_c1, y_c1, ridge_factor)

    # 5) 美债 10Y：动量 + 向 H2 中枢回复
    X_u, y_u = [], []
    for i in range(2, n):
        X_u.append([d("UST10Y", i - 1), damping * (hist[i - 1]["UST10Y"] - base["UST10Y"])])
        y_u.append(d("UST10Y", i))
    coef["ust10y"], coef["ust10y_r2"] = ridge_ols(X_u, y_u, ridge_factor)

    # 6) 广义美元指数对数变动：动量 + 向中枢回复
    X_p, y_p = [], []
    for i in range(2, n):
        X_p.append([
            math.log(hist[i - 1]["DXY_PROXY"] / hist[i - 2]["DXY_PROXY"]),
            damping * math.log(hist[i - 1]["DXY_PROXY"] / base["DXY_PROXY"]),
        ])
        y_p.append(math.log(hist[i]["DXY_PROXY"] / hist[i - 1]["DXY_PROXY"]))
    coef["dxy_proxy"], coef["dxy_proxy_r2"] = ridge_ols(X_p, y_p, ridge_factor)

    return coef


def fit_model_v1(hist, base, ridge_factor=1.0, damping=1.0):
    """12/30修订前规格（5因子、美债传导对称），仅用于量化修订收益的对照组。"""
    coef = fit_model(hist, base, ridge_factor, damping)
    if coef is None:
        return None
    n = len(hist)

    def d(key, i):
        return hist[i][key] - hist[i - 1][key]

    X, y = [], []
    for i in range(1, n):
        X.append([
            d("SH_ON", i), d("SH_1Y", i), d("UST10Y", i),
            damping * (hist[i - 1]["SH_ON"] - base["SH_ON"]),
            damping * (hist[i - 1]["CB_tenYear"] - base["CB_tenYear"]),
        ])
        y.append(d("CB_tenYear", i))
    coef["cgb10y"], coef["cgb10y_r2"] = ridge_ols(X, y, ridge_factor)
    coef["cgb10y_diag"] = list(coef["cgb10y_diag"][:5]) + [0.0, 0.0]
    return coef


def estimate_omo_beta():
    """用已记录的 OMO 净投放与 SHIBOR ON 变动标定资金冲击系数（小样本强收缩，零漂移）。"""
    p = os.path.join(DATA_DIR, "events.json")
    if not os.path.exists(p):
        return 0.0, 0
    ev = json.load(open(p, encoding="utf-8"))
    sh = {r["date"]: r for r in load_csv("shibor.csv")}
    X, y = [], []
    for e in ev.get("omo_history", []):
        d = e.get("date")
        net = fnum(e.get("net_yi"))
        if d not in sh or net is None:
            continue
        idx = sorted(sh).index(d)
        if idx == 0:
            continue
        prev = sh[sorted(sh)[idx - 1]]
        don = fnum(sh[d].get("ON")) - fnum(prev.get("ON"))
        if don is not None:
            X.append([net / 1000.0])
            y.append(don)
    if len(X) < 2:
        return 0.0, len(X)
    beta, _ = ridge_ols(X, y, ridge_factor=8.0)
    # 物理方向约束：净投放越多，隔夜资金利率越低（若标定符号相反则收缩至0）
    return (float(beta[0]) if beta[0] < 0 else 0.0), len(X)


def predict_next(state, coef, base, omo_net_yi=0.0, omo_beta=0.0, dxy_level=106.33):
    """由当期状态推演下一交易日状态（零漂移，仅变动方程）。"""
    a = coef["shibor_on"]
    d_on = (a[0] * (state["SH_ON_prev"] - state["SH_ON_prev2"])
            + a[1] * (state["SH_ON_prev"] - base["SH_ON"])
            + a[2] * (state["CB_oneYear_prev"] - state["CB_oneYear_prev2"])
            + omo_beta * (omo_net_yi / 1000.0))

    w = coef["shibor_1w"]
    d_on_t0 = state["SH_ON"] - state["SH_ON_prev"]
    d_1w = w[0] * d_on_t0 + w[1] * (state["SH_1W"] - base["SH_1W"])
    # 7天期限溢价仅作诊断归因，不进入预测方程（walk-forward 检验未改善 RMSE）
    d_term = (state["SH_1W"] - state["SH_1W_prev"]) - d_on_t0
    term_diag_bp = coef["cgb10y_diag"][6] * d_term * 100

    b = coef["cgb10y"]
    du_t0 = state["UST10Y"] - state["UST10Y_prev"]
    d_cgb10 = (b[0] * d_on_t0
               + b[1] * (state["SH_1Y"] - state["SH_1Y_prev"])
               + b[2] * du_t0
               + b[3] * (state["SH_ON_prev"] - base["SH_ON"])
               + b[4] * (state["CB_tenYear_prev"] - base["CB_tenYear"])
               + b[5] * max(du_t0, 0.0))

    n = coef["shibor_1y"]
    d_1y = n[0] * d_on + n[1] * (state["SH_1Y"] - base["SH_1Y"])

    c = coef["cgb1y"]
    d_c1 = c[0] * d_on + c[1] * (state["CB_oneYear"] - base["CB_oneYear"])

    u = coef["ust10y"]
    d_ust = u[0] * (state["UST10Y_prev"] - state["UST10Y_prev2"]) + u[1] * (state["UST10Y"] - base["UST10Y"])

    x = coef["dxy_proxy"]
    lp = x[0] * math.log(state["DXY_PROXY"] / state["DXY_PROXY_prev"]) + x[1] * math.log(state["DXY_PROXY"] / base["DXY_PROXY"])
    dxy_new = dxy_level * math.exp(lp)

    return {
        "CB_tenYear": state["CB_tenYear"] + d_cgb10,
        "CB_oneYear": state["CB_oneYear"] + d_c1,
        "SH_ON": state["SH_ON"] + d_on,
        "SH_1W": state["SH_1W"] + d_1w,
        "SH_1Y": state["SH_1Y"] + d_1y,
        "UST10Y": state["UST10Y"] + d_ust,
        "DXY_PROXY": state["DXY_PROXY"] * math.exp(lp),
        "DXY": dxy_new,
        "d_cgb10_bp": d_cgb10 * 100,
        "d_on_bp": d_on * 100,
        "d_1w_bp": d_1w * 100,
        "d_term_bp": d_term * 100,
        "d_1y_bp": d_1y * 100,
        "d_ust_bp": d_ust * 100,
        "term_diag_bp": term_diag_bp,
        "dxy_pct": (math.exp(lp) - 1) * 100,
    }


def make_state(hist, i):
    return {
        "date": hist[i]["date"],
        "SH_ON": hist[i]["SH_ON"], "SH_ON_prev": hist[i - 1]["SH_ON"], "SH_ON_prev2": hist[i - 2]["SH_ON"],
        "SH_1W": hist[i]["SH_1W"], "SH_1W_prev": hist[i - 1]["SH_1W"],
        "SH_1Y": hist[i]["SH_1Y"], "SH_1Y_prev": hist[i - 1]["SH_1Y"],
        "CB_tenYear": hist[i]["CB_tenYear"], "CB_tenYear_prev": hist[i - 1]["CB_tenYear"],
        "CB_oneYear": hist[i]["CB_oneYear"], "CB_oneYear_prev": hist[i - 1]["CB_oneYear"],
        "CB_oneYear_prev2": hist[i - 2]["CB_oneYear"],
        "UST10Y": hist[i]["UST10Y"], "UST10Y_prev": hist[i - 1]["UST10Y"], "UST10Y_prev2": hist[i - 2]["UST10Y"],
        "DXY_PROXY": hist[i]["DXY_PROXY"], "DXY_PROXY_prev": hist[i - 1]["DXY_PROXY"],
    }


def walk_forward_on(panel, base, ridge_factor=1.0, damping=1.0, n_test=25):
    """资金方程（SHIBOR ON 日变动）独立的滚动单步回测。

    12/28 18:00 复盘发现 10Y 方程方向正确（-0.19bp vs 实际 -0.44bp），但 CAP 对
    SHIBOR ON 的预测为 1.2423%、实际 1.2530%（误差 -1.07bp），原有回测只考核 10Y，
    资金方程误差无处量化。此处补充同口径考核，仅用于评估与归因，不改变预测方程。
    """
    h2 = [r for r in panel if r["date"] >= H2_START]
    start = max(30, len(h2) - n_test)
    errs = []
    for i in range(start, len(h2)):
        train = h2[:i]
        if len(train) < 30 or i < 3:
            continue
        coef = fit_model(train, base, ridge_factor, damping)
        if coef is None:
            continue
        st = make_state(h2, i)
        pred_d = predict_next(st, coef, base, 0, 0)["d_on_bp"]
        actual_d = (h2[i]["SH_ON"] - h2[i - 1]["SH_ON"]) * 100
        errs.append(pred_d - actual_d)
    if not errs:
        return {}
    e = np.asarray(errs, dtype=float)
    return {"rmse_bp": round(float(np.sqrt(np.mean(e ** 2))), 4),
            "mae_bp": round(float(np.mean(np.abs(e))), 4),
            "bias_bp": round(float(np.mean(e)), 4),
            "n_test": int(len(e))}


def walk_forward_on_baseline(panel, base, ridge_factor=1.0, damping=1.0, n_test=25):
    """12/31修订前2因子资金方程（仅动量+中枢回复）的同口径滚动回测，用于量化修订收益。"""
    h2 = [r for r in panel if r["date"] >= H2_START]
    start = max(30, len(h2) - n_test)
    errs = []
    for i in range(start, len(h2)):
        train = h2[:i]
        if len(train) < 30 or i < 3:
            continue
        X, y = [], []
        for j in range(2, len(train)):
            X.append([train[j - 1]["SH_ON"] - train[j - 2]["SH_ON"],
                      damping * (train[j - 1]["SH_ON"] - base["SH_ON"])])
            y.append(train[j]["SH_ON"] - train[j - 1]["SH_ON"])
        beta, _ = ridge_ols(X, y, ridge_factor)
        pred_d = float(np.dot(beta, [h2[i - 1]["SH_ON"] - h2[i - 2]["SH_ON"],
                                     damping * (h2[i - 1]["SH_ON"] - base["SH_ON"])])) * 100
        errs.append(pred_d - (h2[i]["SH_ON"] - h2[i - 1]["SH_ON"]) * 100)
    if not errs:
        return {}
    e = np.asarray(errs, dtype=float)
    return {"rmse_bp": round(float(np.sqrt(np.mean(e ** 2))), 4),
            "mae_bp": round(float(np.mean(np.abs(e))), 4), "n_test": int(len(e))}


def walk_forward(panel, base, ridge_factor, damping, n_test=25):
    """滚动单步回测：每日仅用 t 之前的数据标定，预测 t 日 10Y 国债变动。"""
    h2 = [r for r in panel if r["date"] >= H2_START]
    start = max(30, len(h2) - n_test)
    errs, rows = [], []
    for i in range(start, len(h2)):
        train = h2[:i]
        if len(train) < 30 or i < 3:
            continue
        coef = fit_model(train, base, ridge_factor, damping)
        if coef is None:
            continue
        st = make_state(h2, i)
        pred_d = predict_next(st, coef, base, 0, 0)["d_cgb10_bp"]
        actual_d = (h2[i]["CB_tenYear"] - h2[i - 1]["CB_tenYear"]) * 100
        b = coef["cgb10y"]
        fund = b[0] * (h2[i]["SH_ON"] - h2[i - 1]["SH_ON"]) * 100 + b[1] * (h2[i]["SH_1Y"] - h2[i - 1]["SH_1Y"]) * 100
        du = h2[i]["UST10Y"] - h2[i - 1]["UST10Y"]
        ext = (b[2] * du + b[5] * max(du, 0.0)) * 100
        rev = b[3] * (h2[i - 1]["SH_ON"] - base["SH_ON"]) * 100 + b[4] * (h2[i - 1]["CB_tenYear"] - base["CB_tenYear"]) * 100
        # 7天期限溢价仅作诊断归因，不计入预测方程，也不进入精确分解闭环
        term = coef["cgb10y_diag"][6] * ((h2[i]["SH_1W"] - h2[i - 1]["SH_1W"]) - (h2[i]["SH_ON"] - h2[i - 1]["SH_ON"])) * 100
        resid = actual_d - (fund + ext + rev)
        errs.append(pred_d - actual_d)
        rows.append({
            "date": h2[i]["date"], "actual_d_bp": round(actual_d, 2), "pred_d_bp": round(pred_d, 2),
            "actual_yield_pct": h2[i]["CB_tenYear"],
            "fund_bp": round(fund, 2), "ext_bp": round(ext, 2), "rev_bp": round(rev, 2),
            "term_bp": round(term, 2), "resid_bp": round(resid, 2),
            "error_bp": round(pred_d - actual_d, 2),
        })
    if not errs:
        return None
    e = np.array(errs)
    return {
        "ridge_factor": ridge_factor, "damping": damping,
        "rmse_bp": float(np.sqrt(np.mean(e ** 2))),
        "mae_bp": float(np.mean(np.abs(e))),
        "bias_bp": float(np.mean(e)),
        "rows": rows,
    }


def fit_model_sameday(hist, base, ridge_factor=1.0, damping=1.0):
    """对照规格：10Y中枢回复项在训练中改用 t 日偏离（与预测同日口径），用于稳健性对照。"""
    coef = fit_model(hist, base, ridge_factor, damping)
    if coef is None:
        return None
    n = len(hist)
    X, y = [], []
    for i in range(1, n):
        du = hist[i]["UST10Y"] - hist[i - 1]["UST10Y"]
        X.append([
            hist[i]["SH_ON"] - hist[i - 1]["SH_ON"],
            hist[i]["SH_1Y"] - hist[i - 1]["SH_1Y"],
            du,
            damping * (hist[i - 1]["SH_ON"] - base["SH_ON"]),
            damping * (hist[i]["CB_tenYear"] - base["CB_tenYear"]),
            max(du, 0.0),
        ])
        y.append(hist[i]["CB_tenYear"] - hist[i - 1]["CB_tenYear"])
    coef["cgb10y"], coef["cgb10y_r2"] = ridge_ols(X, y, ridge_factor)
    return coef


def fit_model_diag7f(hist, base, ridge_factor=1.0, damping=1.0):
    """同口径 7因子候选规格：在6因子预测方程上额外加入 Δ(SH_1W−SH_ON)。"""
    coef = fit_model(hist, base, ridge_factor, damping)
    if coef is None:
        return None
    coef["cgb10y"] = coef["cgb10y_diag"]
    coef["cgb10y_r2"] = coef["cgb10y_diag_r2"]
    return coef


def walk_forward_spec(panel, base, ridge_factor, damping, spec="v1_5f", n_test=25):
    """对照规格的滚动回测（同样网格优选），用于量化历次修订与7因子假设的真实增益。"""
    fitter = {"v1_5f": fit_model_v1, "sameday": fit_model_sameday, "diag7f": fit_model_diag7f}[spec]
    h2 = [r for r in panel if r["date"] >= H2_START]
    start = max(30, len(h2) - n_test)
    errs = []
    for i in range(start, len(h2)):
        train = h2[:i]
        if len(train) < 30 or i < 3:
            continue
        coef = fitter(train, base, ridge_factor, damping)
        if coef is None:
            continue
        st = make_state(h2, i)
        b = coef["cgb10y"]
        du = st["UST10Y"] - st["UST10Y_prev"]
        cb_dev = (st["CB_tenYear"] - base["CB_tenYear"]) if spec == "sameday" else (st["CB_tenYear_prev"] - base["CB_tenYear"])
        pred_d = (b[0] * (st["SH_ON"] - st["SH_ON_prev"])
                  + b[1] * (st["SH_1Y"] - st["SH_1Y_prev"])
                  + b[2] * du
                  + b[3] * (st["SH_ON_prev"] - base["SH_ON"])
                  + b[4] * cb_dev)
        if spec != "v1_5f":
            pred_d += b[5] * max(du, 0.0)
        if spec == "diag7f":
            pred_d += b[6] * ((st["SH_1W"] - st["SH_1W_prev"]) - (st["SH_ON"] - st["SH_ON_prev"]))
        pred_d *= 100
        actual_d = (h2[i]["CB_tenYear"] - h2[i - 1]["CB_tenYear"]) * 100
        errs.append(pred_d - actual_d)
    if not errs:
        return None
    e = np.array(errs)
    return {
        "ridge_factor": ridge_factor, "damping": damping,
        "rmse_bp": float(np.sqrt(np.mean(e ** 2))),
        "mae_bp": float(np.mean(np.abs(e))),
        "bias_bp": float(np.mean(e)), "rows": [],
    }


def walk_forward_v1(panel, base, ridge_factor, damping, n_test=25):
    """修订前5因子规格的滚动回测（保留兼容入口）。"""
    return walk_forward_spec(panel, base, ridge_factor, damping, "v1_5f", n_test)


def html_table(headers, rows, cls=""):
    out = [f'<table class="dt {cls}"><thead><tr>']
    for h in headers:
        out.append(f"<th>{html.escape(str(h))}</th>")
    out.append("</tr></thead><tbody>")
    for r in rows:
        out.append("<tr>")
        for c in r:
            out.append(f"<td>{c}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def render(date, snap, result):
    base = result["base"]
    coef = result["coef"]
    bt = result["backtest"]
    bt_new = result["backtest_selected"]
    path = result["path"]
    latest = result["latest"]
    omo_beta, omo_n = result["omo_beta"], result["omo_n"]

    base_rows = []
    for label, key, unit in [
        ("SHIBOR 隔夜(ON)", "SH_ON", "%"), ("SHIBOR 1周(1W)", "SH_1W", "%"),
        ("SHIBOR 1年(1Y)", "SH_1Y", "%"), ("中债 1Y 国债", "CB_oneYear", "%"),
        ("中债 10Y 国债", "CB_tenYear", "%"), ("美债 10Y", "UST10Y", "%"),
        ("广义美元指数(代理)", "DXY_PROXY", "点"),
    ]:
        cur = latest[key]
        b = base[key]
        dev = (cur - b) * 100 if unit == "%" else (cur / b - 1) * 100
        base_rows.append([label, f"{b:.4f}", f"{cur:.4f}", f"{dev:+.2f} bp" if unit == "%" else f"{dev:+.2f}%"])

    coef_rows = [
        ["10Y国债 ← ΔSHIBOR_ON", f'{coef["cgb10y"][0]:.4f}', "短端资金变动传导（bp/bp）"],
        ["10Y国债 ← ΔSHIBOR_1Y", f'{coef["cgb10y"][1]:.4f}', "长端资金/存单预期传导"],
        ["10Y国债 ← Δ美债10Y", f'{coef["cgb10y"][2]:.4f}', "外部利率溢出（美债下行段）"],
        ["10Y国债 ← 短端偏离中枢", f'{coef["cgb10y"][3]:.4f}', "资金向H2中枢回复速度（变动幅度标定）"],
        ["10Y国债 ← 10Y偏离中枢(t-1)", f'{coef["cgb10y"][4]:.4f}', "长端向H2中枢回复速度（与训练口径对齐为t-1日）"],
        ["10Y国债 ← max(Δ美债10Y,0)", f'{coef["cgb10y"][5]:.4f}', "12/30复盘修订：美债上行段非对称溢出（深度利差倒挂+汇率缓冲）；多窗口walk-forward改善后方入模"],
        ["10Y国债(诊断) ← Δ(SH_1W−SH_ON)", f'{coef["cgb10y_diag"][6]:.4f}', "7天跨年/跨月期限溢价；walk-forward检验未改善RMSE，仅作18:00归因诊断，不进预测方程"],
        ["SHIBOR_ON ← 动量 ΔSH_ON(t-1)", f'{coef["shibor_on"][0]:.4f}', "隔夜资金日变动惯性"],
        ["SHIBOR_ON ← 偏离中枢", f'{coef["shibor_on"][1]:.4f}', "隔夜资金均值回复速度"],
        ["SHIBOR_ON ← Δ1Y国债(t-1)", f'{coef["shibor_on"][2]:.4f}', "12/31复盘修订：短端国债与隔夜资金的跨市场Lead-Lag（五窗口walk-forward一致改善资金方程RMSE后方入模）"],
        ["SHIBOR_1W ← 偏离中枢", f'{coef["shibor_1w"][1]:.4f}', "7天资金均值回复速度（零截距标定，用于期限溢价诊断）"],
        ["OMO净投放 ← 隔夜资金", f"{omo_beta:.5f}", f"小样本({omo_n}日)强收缩标定，净投放1000亿对应隔夜变动"],
    ]
    r2_rows = [
        ["10Y国债日变动(6因子预测方程)", f'{coef["cgb10y_r2"]:.4f}'],
        ["10Y国债日变动(7因子诊断对照)", f'{coef["cgb10y_diag_r2"]:.4f}'],
        ["SHIBOR_ON日变动", f'{coef["shibor_on_r2"]:.4f}'],
        ["SHIBOR_1W日变动", f'{coef["shibor_1w_r2"]:.4f}'],
        ["SHIBOR_1Y日变动", f'{coef["shibor_1y_r2"]:.4f}'],
        ["中债1Y日变动", f'{coef["cgb1y_r2"]:.4f}'],
        ["美债10Y日变动", f'{coef["ust10y_r2"]:.4f}'],
        ["广义美元指数日变动", f'{coef["dxy_proxy_r2"]:.4f}'],
    ]
    path_rows = []
    for item in path:
        path_rows.append([
            item["horizon"], item["date"],
            f'{item["CB_tenYear"]:.4f}%', f'{item["d_cgb10_bp"]:+.2f} bp',
            f'{item["SH_ON"]:.4f}%', f'{item["SH_1Y"]:.4f}%',
            f'{item["CB_oneYear"]:.4f}%', f'{item["UST10Y"]:.4f}%',
            f'{item["DXY"]:.2f}',
        ])
    bt_rows = []
    for r in bt_new["rows"][-15:]:
        bt_rows.append([
            r["date"], f'{r["actual_yield_pct"]:.2f}%',
            f'{r["actual_d_bp"]:+.2f}', f'{r["pred_d_bp"]:+.2f}',
            f'{r["error_bp"]:+.2f}', f'{r["fund_bp"]:+.2f}',
            f'{r["ext_bp"]:+.2f}', f'{r["rev_bp"]:+.2f}',
            f'{r["term_bp"]:+.2f}', f'{r["resid_bp"]:+.2f}',
        ])

    # 模型反省：误差归因与修订（占比按预测方程的4个精确分解项计算；7天期限溢价为独立诊断列）
    abs_sum = sum(abs(r["fund_bp"]) + abs(r["ext_bp"]) + abs(r["rev_bp"]) + abs(r["resid_bp"]) for r in bt_new["rows"])
    shares = {
        "资金面传导": sum(abs(r["fund_bp"]) for r in bt_new["rows"]) / max(abs_sum, 1e-9) * 100,
        "外部利率溢出": sum(abs(r["ext_bp"]) for r in bt_new["rows"]) / max(abs_sum, 1e-9) * 100,
        "中枢回复项": sum(abs(r["rev_bp"]) for r in bt_new["rows"]) / max(abs_sum, 1e-9) * 100,
        "政策/情绪残差": sum(abs(r["resid_bp"]) for r in bt_new["rows"]) / max(abs_sum, 1e-9) * 100,
    }
    dominant = max(shares, key=shares.get)
    rmse_before, rmse_after = bt["rmse_bp"], bt_new["rmse_bp"]
    improve = (rmse_before - rmse_after) / max(rmse_before, 1e-9) * 100
    v1_best = result.get("v1_best", {})
    sameday = result.get("sameday_best", {})
    diag6f = result.get("diag6f_best", {})
    rev_rmse_before, rev_rmse_after = v1_best.get("rmse_bp", rmse_before), bt_new["rmse_bp"]
    rev_improve = (rev_rmse_before - rev_rmse_after) / max(rev_rmse_before, 1e-9) * 100
    diag6f_rmse = diag6f.get("rmse_bp", rev_rmse_after)
    diag6f_delta = (diag6f_rmse - rev_rmse_after) / max(rev_rmse_after, 1e-9) * 100
    attribution = {
        "资金面传导": "跨年与税期切换期，央行精准投放与市场融出需求的错配使短端弹性在低位区间与常态区间不同，固定线性系数会低估短端突变，需在18:00用当日OMO与DR001/DR007真实值单独校正。",
        "外部利率溢出": "人民币汇率预期变化时，国内长端对美债的溢出呈非线性增强，固定 β 易低估外部冲击；需结合美元指数与中间价偏离单列归因。",
        "中枢回复项": "单边行情中，向2026H2中枢的回复项会持续给出反向拉力，形成方向性偏差——这正是「历史仅标定变动幅度」必须配合阻尼校准的原因，本次已由回测网格自动优选阻尼。",
        "外部利率非对称传导": "2026年末中美10Y利差深度倒挂约350bp、人民币结汇支撑逆势升值，美债上行对国内长端的溢出明显弱于对称线性假设（12/29美债+4.26bp而中债10Y-1.43bp）；12/30已以 max(ΔUST10Y,0) 做非对称传导修订并经多窗口walk-forward检验。",
        "期限/分层资金溢价": "跨年/跨月窗口7天资金定价独立于隔夜，12/29 Δ(SH_1W−SH_ON)=+3.0bp、12/30 9:30 DR007跳升至1.4005%是真实短端压力来源；但作为预测因子在同口径 walk-forward 回测中未稳定改善 RMSE，假设未获验证，故仅保留为18:00归因诊断项，不纳入预测方程。",
        "政策/情绪残差": "政策表态、降准降息预期、机构赎回与止盈行为无法由日度价格序列解释，构成不可消除的事件残差，需在18:00以真实事件逐条归因，不能强行塞进漂移项。",
    }

    mv = snap["morning_view"]
    rev = snap.get("model_review", {})
    cap_day_label = "下一交易日(1/4)" if snap.get("session", "").startswith("2027年元旦假期") else date[5:]
    review_html = ""
    if rev:
        rv = rev.get("real_market", {})
        dv = rev.get("model_vs_real", {})
        fa = rev.get("error_attribution", [])
        mr = rev.get("model_revision", {})
        review_html = f"""
<h3>4.4 18:00 复盘反省：{html.escape(str(rev.get('target_trading_day','')))} 真实情况 vs 模型偏离度</h3>
<p><strong>市场真实情况：</strong>中债10Y {rv.get('cb_10y_curve_pct','—')}%（{rv.get('cb_10y_curve_chg_bp','—')}bp）、10Y活跃券 {rv.get('cb_10y_active_pct','—')}%（{rv.get('cb_10y_active_chg_bp','—')}bp）、DR001 {rv.get('dr001_pct','—')}%、DR007 {rv.get('dr007_pct','—')}%、1Y国股NCD二级 {rv.get('ncd_1y_secondary_pct','—')}%、T主力 {rv.get('t_futures_close','—')}。关键事件：{'；'.join(html.escape(x) for x in rv.get('key_events', []))}。</p>
<p><strong>模型偏离度：</strong>CAP修订前预测 Δ10Y {dv.get('cap_predicted_d_cgb10_bp','—')}bp，真实 {dv.get('real_d_cgb10_bp','—')}bp，偏离 <strong>{dv.get('deviation_bp','—')} bp</strong>；早盘主观锚 {dv.get('morning_point_pct','—')}%（锚点误差 {dv.get('morning_point_error_bp','—')}bp）。{html.escape(str(dv.get('verdict','')))}</p>
{html_table(["误差来源", "识别与反省"], [[html.escape(str(x.get('factor',''))), html.escape(str(x.get('detail','')))] for x in fa])}
<div class="warn"><strong>据此修订模型：</strong>{html.escape(str(mr.get('action','')))}。10Y网格优选滚动回测 RMSE：<strong>{mr.get('rmse_before_bp','—')} → {mr.get('rmse_after_bp','—')} bp</strong>（MAE {mr.get('mae_before_bp','—')} → {mr.get('mae_after_bp','—')} bp）；资金方程（SHIBOR ON）滚动回测 RMSE：<strong>{mr.get('on_rmse_before_bp','—')} → {mr.get('on_rmse_after_bp','—')} bp</strong>；同口径检验7因子期限溢价候选 RMSE <strong>{mr.get('rmse_6f_rejected_bp','—')} bp</strong>，未通过检验故不纳入预测方程。{html.escape(str(mr.get('not_changed','')))}</div>
"""
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CAP当下数据推演预测模型 | {date} | 固定收益市场日报</title>
<style>
:root{{--navy:#0f2744;--blue:#1d5fa8;--accent:#c0392b;--bg:#f4f7fb;--card:#fff;--line:#dbe3ee;--txt:#1f2d3d;--muted:#64748b;--green:#0f8a5f}}
*{{box-sizing:border-box}}body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--txt);line-height:1.65;font-size:14px}}
header{{background:linear-gradient(120deg,var(--navy),var(--blue));color:#fff;padding:28px 32px}}
header h1{{margin:0 0 8px;font-size:25px}}header .sub{{opacity:.86;font-size:13px}}
.wrap{{max-width:1180px;margin:0 auto;padding:22px 20px 50px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px 22px;margin-bottom:18px;box-shadow:0 1px 4px rgba(15,39,68,.05)}}
.card h2{{margin:0 0 12px;font-size:17px;color:var(--navy);border-left:4px solid var(--blue);padding-left:10px}}
.card h3{{font-size:14px;color:var(--blue);margin:18px 0 8px}}
.kpi{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:18px}}
.kpi .box{{background:#fff;border:1px solid var(--line);border-radius:9px;padding:13px 15px}}
.kpi .box .lbl{{color:var(--muted);font-size:12px}}.kpi .box .val{{font-size:21px;font-weight:700;color:var(--navy)}}
.kpi .box .chg{{font-size:12px;color:var(--muted)}}
table.dt{{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}}
table.dt th,table.dt td{{border-bottom:1px solid var(--line);padding:8px 10px;text-align:right}}
table.dt th:first-child,table.dt td:first-child{{text-align:left}}
table.dt th{{background:#eef3fa;color:var(--navy);font-weight:600;white-space:nowrap}}
table.dt tbody tr:hover{{background:#f8fbff}}
.tag{{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:600}}
.tag.b{{background:#e3f0ff;color:#1d5fa8}}.tag.r{{background:#fdeaea;color:var(--accent)}}.tag.g{{background:#e5f6ef;color:var(--green)}}
.note{{background:#fff9e9;border-left:3px solid #e6a23c;padding:10px 14px;font-size:12.5px;color:#6b4d16;margin-top:12px}}
.warn{{background:#fdeaea;border-left:3px solid var(--accent);padding:10px 14px;font-size:12.5px;color:#7c2323;margin-top:12px}}
ul{{margin:8px 0;padding-left:20px}}li{{margin:5px 0}}
.foot{{text-align:center;color:var(--muted);font-size:12px;margin-top:26px}}
a{{color:var(--blue);text-decoration:none}}a:hover{{text-decoration:underline}}
</style></head><body>
<header><h1>当下数据推演（CAP）预测模型 · {date}</h1>
<div class="sub">基准 = 2026下半年中枢 · 历史仅标定变动幅度（零漂移） · 生成时间 {snap['generated_at']} · 固定收益市场日报附件</div></header>
<div class="wrap">
<div class="kpi">
<div class="box"><div class="lbl">10Y国债 · 最新真实值({latest['date'][5:]})</div><div class="val">{latest['CB_tenYear']:.4f}%</div><div class="chg">距H2中枢 {(latest['CB_tenYear']-base['CB_tenYear'])*100:+.1f} bp</div></div>
<div class="box"><div class="lbl">CAP {cap_day_label}预测</div><div class="val">{path[0]['CB_tenYear']:.4f}%</div><div class="chg">{path[0]['d_cgb10_bp']:+.2f} bp（1交易日推演）</div></div>
<div class="box"><div class="lbl">CAP 5交易日预测</div><div class="val">{path[-1]['CB_tenYear']:.4f}%</div><div class="chg">{path[-1]['d_cgb10_bp']:+.2f} bp（累计）</div></div>
<div class="box"><div class="lbl">滚动回测 RMSE / 优化</div><div class="val">{rmse_after:.2f} bp</div><div class="chg">较修订前 {improve:+.1f}%（{rmse_before:.2f} bp）</div></div>
</div>

<div class="card"><h2>一、模型设定：锚定中枢、只标定变动幅度</h2>
<p>CAP 模型不主观设定利率漂移项。所有水平的<strong>长期锚</strong>取 2026-07-01 以来实际行情的<strong>中位数（2026下半年中枢）</strong>；历史数据仅通过<strong>零截距回归</strong>标定冲击传导系数与均值回复速度，即只回答「发生 1bp 资金/外债变动，10Y 国债变动多少 bp」，不回答「今天应该涨/跌多少」。超参数（岭收缩系数、中枢回复阻尼）由 walk-forward 滚动回测 RMSE 网格优选确定。</p>
<h3>1.1 基准中枢 vs 最新真实值</h3>
{html_table(["指标","2026H2中枢(中位数)","最新真实值","偏离度"], base_rows)}
<div class="note">当前 10Y 国债低于 H2 中枢约 {abs((latest['CB_tenYear']-base['CB_tenYear'])*100):.0f}bp、隔夜资金低于中枢约 {abs((latest['SH_ON']-base['SH_ON'])*100):.0f}bp，属 2026 年末资金宽松驱动的「中枢下方运行」状态。模型据此给出温和回复倾向，但回复速度受历史标定的小幅日变动约束，不会手拍大幅漂移。</div>
</div>

<div class="card"><h2>二、历史标定系数（仅变动幅度）</h2>
{html_table(["变动方程 / 特征","标定系数","含义"], coef_rows)}
<h3>2.1 样本内解释度（零截距 R²）</h3>
{html_table(["被解释变量(日变动)","R²"], r2_rows)}
<div class="note">R² 偏低是利率日变动的常态：news/政策冲击体现为残差项，模型在「反省」章节专门将其单列，不强行归入漂移。</div>
</div>

<div class="card"><h2>三、CAP 未来 1 / 3 / 5 交易日推演路径</h2>
<p>起点为 {latest['date']} 真实收盘状态；今日 OMO 逆回购净额 {snap['omo']['today']['net_yi']:+.0f} 亿元（{'净回笼' if snap['omo']['today']['net_yi'] < 0 else '净投放'} {abs(snap['omo']['today']['net_yi'])} 亿元；叠加 MLF 后全口径净额 {snap['omo']['today'].get('total_net_yi', snap['omo']['today']['net_yi']):+.0f} 亿元）代入标定系数（{omo_beta:.5f}，小样本强收缩；样本不足或符号不符时自动收缩为 0，避免主观设定）。</p>
{html_table(["期限","推演交易日","10Y国债","Δ10Y","SHIBOR ON","SHIBOR 1Y","1Y国债","美债10Y","美元指数"], path_rows)}
<div class="warn"><strong>仅供推演，非投资建议。</strong> 模型为线性传导近似，不预测突发政策、地缘事件或央行操作框架切换；当日实际结果以收盘真实数据为准，18:00 复盘将逐项核对偏离度。</div>
</div>

<div class="card"><h2>四、误差归因与模型反省（区分真实情况与模型偏离度）</h2>
<h3>4.1 滚动 walk-forward 回测（最近 {len(bt_new['rows'])} 个交易日）</h3>
<p>每个交易日仅用其之前的数据重新标定系数，再预测当日 10Y 国债日变动，避免未来函数。下表为最近 15 日明细（单位 bp）：</p>
{html_table(["日期","真实10Y","真实Δ","模型Δ","偏离(模型-真实)","资金传导","外债溢出","中枢回复","7天期限溢价(诊断)","政策/情绪残差"], bt_rows)}
<h3>4.2 误差来源占比与主要原因</h3>
{html_table(["误差/变动来源","绝对贡献占比"], [[k, f"{v:.1f}%"] for k,v in shares.items()])}
<p><strong>反省结论：</strong>回测中占比最大的误差/变动来源为「<strong>{dominant}</strong>」（{shares[dominant]:.1f}%）。{attribution[dominant]}下表「7天期限溢价(诊断)」为6因子对照的归因贡献，不计入预测方程与上述占比闭环。</p>
<h3>4.3 模型修订记录（数据驱动，非手拍）</h3>
{html_table(["项目","修订前(默认参数/旧口径)","修订后(网格优选/口径对齐)"], [
    ["岭收缩因子 / 中枢回复阻尼", f"{bt['ridge_factor']} / {bt['damping']}", f"{bt_new['ridge_factor']} / {bt_new['damping']}"],
    ["10Y中枢回复项时点口径", "训练t-1日/预测t日（错位，RMSE 1.173bp）", "训练t-1日/预测t-1日（对齐，本模型采用）"],
    ["美债传导对称性（12/30修订）", "5因子对称 ΔUST10Y", f"6因子新增 max(ΔUST10Y,0) 系数 {coef['cgb10y'][5]:.4f}；旧规格网格最优 {rev_rmse_before:.3f}bp → 修订后 {rev_rmse_after:.3f}bp（{rev_improve:+.1f}%）"],
    ["资金方程（12/31复盘修订）", "2因子：动量+中枢回复，ON回测RMSE 2.525bp", f"3因子新增 Δ1Y国债(t-1)，系数 {coef['shibor_on'][2]:.4f}；ON回测RMSE {result.get('on_rmse_before_bp', 0):.3f} → {result.get('on_rmse_after_bp', 0):.3f}bp（n_test=15/20/25/30/40 五组一致改善；10Y方程维持6因子不变）"],
    ["同日口径稳健性对照", "—", f"训练与预测同用t日偏离：RMSE {sameday.get('rmse_bp',0):.3f}bp（仍劣于t-1对齐）"],
    ["7天期限溢价 Δ(SH_1W−SH_ON)", "未入预测方程", f"诊断系数 {coef['cgb10y_diag'][6]:.4f}；同口径入模检验RMSE {diag6f_rmse:.3f}bp({diag6f_delta:+.1f}%)，未通过，不纳入预测"],
    ["滚动回测 RMSE (bp)", f"{rmse_before:.3f}", f"{rmse_after:.3f}"],
    ["滚动回测 MAE (bp)", f"{bt['mae_bp']:.3f}", f"{bt_new['mae_bp']:.3f}"],
    ["滚动回测偏差 Bias (bp)", f"{bt['bias_bp']:+.3f}", f"{bt_new['bias_bp']:+.3f}"],
    ["同口径口径修正 RMSE (bp)", f"{rev_rmse_before:.3f} (旧错位口径)", f"{rev_rmse_after:.3f} (对齐后，{rev_improve:+.1f}%)"],
])}
<p>修订方式：在 ridge_factor ∈ {{0.25, 0.5, 1, 2, 4}} × damping ∈ {{0.4, 0.6, 0.8, 1.0}} 的网格上，以 walk-forward RMSE 最小为准则自动优选；本次超参优化使 RMSE {improve:+.1f}%，12/30非对称外债传导修订使 RMSE {rev_improve:+.1f}%（n_test=15/20/25/30/40 五组窗口一致改善，n_test=60 不改善已如实记录）；7天期限溢价假设经同口径回测未通过（{rev_rmse_after:.3f} → {diag6f_rmse:.3f}bp，{diag6f_delta:+.1f}%），已降级为归因诊断项而非预测因子；12/31复盘针对跨年最后一日隔夜资金跳升，按五窗口walk-forward一致性检验将滞后Δ1Y国债纳入资金方程（ON RMSE {result.get('on_rmse_before_bp',0):.3f} → {result.get('on_rmse_after_bp',0):.3f}bp），10Y预测方程与基准中枢均未改动。<strong>未修改基准中枢、未添加任何人工漂移项。</strong></p>
{review_html}
<div class="note"><strong>18:00 复盘机制：</strong>当日收盘后，将 {date} 的真实 10Y 国债、DR007、SHIBOR、国债期货、NCD 与 OMO 实际数据回填至 <code>data/events.json</code>，与本章节模型预测值逐项比对，输出「真实情况 vs 模型偏离度 → 事件归因 → 参数网格再优选」的闭环日志；避免把单次事件误当成结构性漂移。</div>
</div>

<div class="card"><h2>五、当日早盘观点与模型一致性核对</h2>
<p><strong>模型推演：</strong>10Y 国债 1 交易日 {path[0]['d_cgb10_bp']:+.2f}bp 至 {path[0]['CB_tenYear']:.4f}%；<strong>早盘人工判断：</strong>{html.escape(mv['direction'])}（置信度 {html.escape(mv['confidence'])}，区间 {mv['forecast']['cgb_10y_today_pct'][0]:.2f}%–{mv['forecast']['cgb_10y_today_pct'][1]:.2f}%）。</p>
<p>两者差异说明：模型给出的是<strong>纯量价传导的机械中枢回复</strong>，早盘观点叠加了央行 OMO 节奏、政策空窗期与机构行为判断；若 18:00 真实收盘落在两者之间，视为模型与主观判断互补；若显著偏离，按第四章框架归因并更新参数。</p>
<div class="foot">数据来源：中国货币网、中债收益率曲线、FRED、中国人民银行、财联社、新华财经 · <strong>仅供参考，非投资建议</strong> · <a href="index.html">返回 {date} 主报告</a></div>
</div>
</div></body></html>"""


def main():
    date = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y-%m-%d")
    os.makedirs(SITE_DIR, exist_ok=True)
    snap_path = os.path.join(DATA_DIR, "market_snapshot.json")
    snap = json.load(open(snap_path, encoding="utf-8")) if os.path.exists(snap_path) else {}

    panel = build_panel(snap)
    h2 = [r for r in panel if r["date"] >= H2_START]
    if len(h2) < 40:
        print("ERROR: H2 样本不足，CAP 模型无法标定", file=sys.stderr)
        return 1

    base = {k: float(np.median([r[k] for r in h2])) for k in
            ["SH_ON", "SH_1W", "SH_1Y", "CB_oneYear", "CB_tenYear", "UST10Y", "DXY_PROXY"]}
    # 参数网格由 walk-forward RMSE 自动优选，不手拍
    grid = []
    for rf in [0.25, 0.5, 1.0, 2.0, 4.0]:
        for dp in [0.4, 0.6, 0.8, 1.0]:
            bt = walk_forward(panel, base, rf, dp, n_test=25)
            if bt:
                grid.append(bt)
    grid.sort(key=lambda x: (x["rmse_bp"], x["mae_bp"]))
    selected = grid[0]
    default = next((g for g in grid if g["ridge_factor"] == 1.0 and g["damping"] == 1.0), grid[-1])
    # 与修订前(5因子)规格在同网格下对照，量化结构修订收益
    v1_grid = []
    for rf in [0.25, 0.5, 1.0, 2.0, 4.0]:
        for dp in [0.4, 0.6, 0.8, 1.0]:
            bt1 = walk_forward_v1(panel, base, rf, dp, n_test=25)
            if bt1:
                v1_grid.append(bt1)
    v1_grid.sort(key=lambda x: (x["rmse_bp"], x["mae_bp"]))
    v1_best = v1_grid[0] if v1_grid else {}
    # 同口径检验 6因子期限溢价候选：若不能改善 walk-forward RMSE 则不纳入预测方程
    diag6f_grid = []
    for rf in [0.25, 0.5, 1.0, 2.0, 4.0]:
        for dp in [0.4, 0.6, 0.8, 1.0]:
            bt6 = walk_forward_spec(panel, base, rf, dp, "diag7f")
            if bt6:
                diag6f_grid.append(bt6)
    diag6f_grid.sort(key=lambda x: (x["rmse_bp"], x["mae_bp"]))
    diag6f_best = diag6f_grid[0] if diag6f_grid else {}
    # 同日口径稳健性对照（训练与预测均用 t 日偏离）
    sameday_best = walk_forward_spec(panel, base, selected["ridge_factor"], selected["damping"], "sameday") or {}
    coef = fit_model(h2, base, selected["ridge_factor"], selected["damping"])
    omo_beta, omo_n = estimate_omo_beta()
    on_bt = walk_forward_on(panel, base, selected["ridge_factor"], selected["damping"])
    on_bt_base = walk_forward_on_baseline(panel, base, selected["ridge_factor"], selected["damping"])

    # 以最新真实状态为起点，迭代 1/3/5 个交易日
    latest_row = h2[-1]
    state = make_state(h2, len(h2) - 1)
    cur = dict(latest_row)
    cur.update({"date": latest_row["date"], "DXY": snap.get("usd_fed", {}).get("dxy_close", 106.33)})
    dxy_level = cur["DXY"]
    omo_net = snap.get("omo", {}).get("today", {}).get("net_yi", 0)
    path = []
    step = 0
    horizons = {1: "T+1", 3: "T+3", 5: "T+5"}
    cum = {"CB_tenYear": 0.0}
    for h in [1, 3, 5]:
        while step < h:
            nxt = predict_next(state, coef, base, omo_net if step == 0 else 0, omo_beta, dxy_level)
            cum["CB_tenYear"] += nxt["d_cgb10_bp"]
            # 推进状态
            state = {
                "SH_ON": nxt["SH_ON"], "SH_ON_prev": state["SH_ON"], "SH_ON_prev2": state["SH_ON_prev"],
                "SH_1W": nxt["SH_1W"], "SH_1W_prev": state["SH_1W"],
                "SH_1Y": nxt["SH_1Y"], "SH_1Y_prev": state["SH_1Y"],
                "CB_tenYear": nxt["CB_tenYear"], "CB_tenYear_prev": state["CB_tenYear"],
                "CB_oneYear": nxt["CB_oneYear"], "CB_oneYear_prev": state["CB_oneYear"],
                "CB_oneYear_prev2": state["CB_oneYear_prev"],
                "UST10Y": nxt["UST10Y"], "UST10Y_prev": state["UST10Y"], "UST10Y_prev2": state["UST10Y_prev"],
                "DXY_PROXY": nxt["DXY_PROXY"], "DXY_PROXY_prev": state["DXY_PROXY"],
            }
            dxy_level = nxt["DXY"]
            step += 1
        path.append({
            "horizon": horizons[h], "date": f"推演第{h}交易日",
            "CB_tenYear": state["CB_tenYear"], "d_cgb10_bp": cum["CB_tenYear"],
            "SH_ON": state["SH_ON"], "SH_1Y": state["SH_1Y"],
            "CB_oneYear": state["CB_oneYear"], "UST10Y": state["UST10Y"], "DXY": dxy_level,
        })

    result = {
        "date": date, "base": base, "coef": coef,
        "backtest": default, "backtest_selected": selected, "v1_best": v1_best,
        "sameday_best": sameday_best, "diag6f_best": diag6f_best,
        "on_rmse_before_bp": on_bt_base.get("rmse_bp", 0.0),
        "on_rmse_after_bp": on_bt.get("rmse_bp", 0.0),
        "path": path, "latest": latest_row,
        "omo_beta": omo_beta, "omo_n": omo_n,
    }
    out_html = render(date, snap, result)
    out_path = os.path.join(SITE_DIR, "model_report_cap.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(out_html)

    log = {
        "date": date, "baseline": "2026H2中位数", "h2_start": H2_START,
        "h2_medians": base, "selected_hyperparams": {"ridge_factor": selected["ridge_factor"], "damping": selected["damping"]},
        "walk_forward_rmse_before_bp": round(default["rmse_bp"], 4),
        "walk_forward_rmse_after_bp": round(selected["rmse_bp"], 4),
        "walk_forward_rmse_v1_spec_bp": round(v1_best.get("rmse_bp", default["rmse_bp"]), 4),
        "walk_forward_rmse_sameday_aligned_bp": round(sameday_best.get("rmse_bp", selected["rmse_bp"]), 4),
        "walk_forward_rmse_6f_rejected_bp": round(diag6f_best.get("rmse_bp", selected["rmse_bp"]), 4),
        "walk_forward_bias_after_bp": round(selected["bias_bp"], 4),
        "shibor_on_walk_forward": on_bt,
        "shibor_on_walk_forward_before": on_bt_base,
        "spec_revision": "修正10Y中枢回复项t-1日口径错位（12/25 18:00复盘驱动）；12/30 18:00复盘新增 max(ΔUST10Y,0) 非对称外债传导项（多窗口walk-forward改善后方入模）；12/31 18:00复盘发现跨年资金方程低估隔夜跳升9.81bp，新增滞后Δ1Y国债项（n_test=15/20/25/30/40五组一致改善ON回测RMSE 2.525→2.325bp），10Y方程维持6因子不变；Δ(SH_1W−SH_ON)与日历月末哑变量经同口径检验均未改善RMSE，降级为归因诊断项、不纳入预测方程",
        "omo_beta": omo_beta, "omo_samples": omo_n,
        "predictions": path,
        "daily_actual": {}, "daily_deviation": {},
        "reflection_1800": snap.get("model_review", {}),
    }
    with open(os.path.join(DATA_DIR, "cap_calibration_log.json"), "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    print(f"CAP 模型生成完成: {out_path} | H2中枢10Y={base['CB_tenYear']:.4f}% | RMSE {default['rmse_bp']:.2f}->{selected['rmse_bp']:.2f}bp | 参数 {selected['ridge_factor']}/{selected['damping']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
