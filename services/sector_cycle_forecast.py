# -*- coding: utf-8 -*-
"""Forecast persistent fine-sector L2 inflow over the next 5/7 sessions.

The model is deliberately separate from V5.2, V6.2 and the production ZB
scanner.  It reads six months of point-in-time ClickHouse-derived sector
features from PostgreSQL, uses chronological fit/calibration/test windows and
never uses a label whose forward horizon has not finished.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.compose import ColumnTransformer
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from core.l2_pg import fetchall_dict


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "strategy_replay" / "sector_cycle_forecast.json"
REPORT = OUTPUT.with_suffix(".md")

RAW_FEATURES = [
    "coverage_ratio", "member_count", "net_active_ratio", "big_net_ratio",
    "positive_member_ratio", "top1_concentration", "top3_concentration",
    "hhi_concentration", "leader_relative_strength", "sector_rank",
    "rank_change_1d", "rank_change_3d", "rank_change_5d",
    "inflow_days_3d", "inflow_days_5d", "rotation_score",
]
ROLL_BASE = [
    "net_active_ratio", "big_net_ratio", "positive_member_ratio",
    "leader_relative_strength", "rotation_score",
]


def load_rows() -> list[dict]:
    return fetchall_dict(
        """SELECT trade_date,sector_code,sector_name,member_count,coverage_ratio,
                  total_turnover,big_net_amount,
                  net_active_ratio,big_net_ratio,positive_member_ratio,
                  top1_concentration,top3_concentration,hhi_concentration,
                  leader_code,leader_name,leader_relative_strength,sector_rank,
                  rank_change_1d,rank_change_3d,rank_change_5d,
                  inflow_days_3d,inflow_days_5d,rotation_score,rotation_state
           FROM sector_l2_daily_features_current
           WHERE sector_type='tushare_industry'
             AND source_type='ClickHouse'
             AND completeness_status='COMPLETE'
             AND coverage_ratio>=0.80
           ORDER BY trade_date,sector_code"""
    )


def prepare_frame(rows: Iterable[dict]) -> tuple[pd.DataFrame, list[str]]:
    frame = pd.DataFrame(list(rows))
    if frame.empty:
        raise RuntimeError("no complete ClickHouse sector features")
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    for column in RAW_FEATURES:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    for column in ("total_turnover", "big_net_amount"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.sort_values(["sector_code", "trade_date"]).reset_index(drop=True)

    count_by_day = frame.groupby("trade_date")["sector_code"].transform("count")
    frame["rank_percentile"] = 1.0 - (
        (frame["sector_rank"].fillna(count_by_day) - 1.0)
        / np.maximum(count_by_day - 1.0, 1.0)
    )
    grouped = frame.groupby("sector_code", group_keys=False)
    temporal_features: list[str] = []
    for column in ROLL_BASE:
        for window in (3, 5, 10):
            name = f"{column}_mean_{window}d"
            frame[name] = grouped[column].transform(
                lambda values, w=window: values.rolling(w, min_periods=max(2, w // 2)).mean()
            )
            temporal_features.append(name)
        for lag in (3, 5):
            name = f"{column}_delta_{lag}d"
            frame[name] = frame[column] - grouped[column].shift(lag)
            temporal_features.append(name)
    frame["member_count_log"] = np.log1p(frame["member_count"].clip(lower=0))
    features = RAW_FEATURES + ["rank_percentile", "member_count_log"] + temporal_features
    return frame, features


def attach_target(frame: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Add a future-only label; the current session is not part of the target."""
    output = frame.copy()
    grouped = output.groupby("sector_code", group_keys=False)
    future_big = [grouped["big_net_ratio"].shift(-step) for step in range(1, horizon + 1)]
    future_amount = [grouped["big_net_amount"].shift(-step) for step in range(1, horizon + 1)]
    future_breadth = [
        grouped["positive_member_ratio"].shift(-step) for step in range(1, horizon + 1)
    ]
    big_matrix = pd.concat(future_big, axis=1)
    amount_matrix = pd.concat(future_amount, axis=1)
    breadth_matrix = pd.concat(future_breadth, axis=1)
    complete = (
        big_matrix.notna().sum(axis=1).eq(horizon)
        & amount_matrix.notna().sum(axis=1).eq(horizon)
        & breadth_matrix.notna().sum(axis=1).eq(horizon)
    )
    required_positive = math.ceil(horizon / 2)
    target = (
        (amount_matrix.gt(0).sum(axis=1) >= required_positive)
        & (amount_matrix.sum(axis=1) > 0)
        & (big_matrix.mean(axis=1) > 0)
        & (breadth_matrix.mean(axis=1) >= 0.50)
    )
    output[f"target_{horizon}d"] = np.where(complete, target.astype(int), np.nan)
    output[f"future_big_ratio_mean_{horizon}d"] = big_matrix.mean(axis=1).where(complete)
    output[f"future_big_amount_sum_{horizon}d"] = amount_matrix.sum(axis=1).where(complete)
    output[f"future_positive_days_{horizon}d"] = amount_matrix.gt(0).sum(axis=1).where(complete)

    # A sector-specific base rate that is available at the prediction date:
    # the label from t-horizon is the newest label that has fully matured.
    matured = output.groupby("sector_code")[f"target_{horizon}d"].shift(horizon)
    output[f"sector_prior_{horizon}d"] = matured.groupby(output["sector_code"]).transform(
        lambda values: values.expanding(min_periods=5).mean()
    )
    return output


def _base_model(features: list[str]) -> Pipeline:
    numeric = Pipeline([
        ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
        ("scale", StandardScaler()),
    ])
    return Pipeline([
        ("prepare", ColumnTransformer([("numeric", numeric, features)], remainder="drop")),
        ("model", LogisticRegression(C=0.35, max_iter=3000, class_weight="balanced")),
    ])


def _fit_calibrated(train: pd.DataFrame, calibration: pd.DataFrame,
                    features: list[str], target: str):
    base = _base_model(features)
    base.fit(train[features], train[target].astype(int))
    model = CalibratedClassifierCV(FrozenEstimator(base), method="sigmoid")
    model.fit(calibration[features], calibration[target].astype(int))
    return model


def fit_evaluate_forecast(frame: pd.DataFrame, base_features: list[str], horizon: int) -> dict:
    target = f"target_{horizon}d"
    prior = f"sector_prior_{horizon}d"
    features = base_features + [prior]
    labelled = frame[frame[target].notna()].copy()
    dates = sorted(labelled["trade_date"].unique())
    if len(dates) < 60:
        raise RuntimeError(f"only {len(dates)} labelled dates for {horizon}d")

    fit_end = dates[max(0, int(len(dates) * 0.60) - 1)]
    calibration_end = dates[max(1, int(len(dates) * 0.80) - 1)]
    fit = labelled[labelled["trade_date"] <= fit_end]
    calibration = labelled[(labelled["trade_date"] > fit_end) & (labelled["trade_date"] <= calibration_end)]
    test = labelled[labelled["trade_date"] > calibration_end]
    model = _fit_calibrated(fit, calibration, features, target)
    probability = model.predict_proba(test[features])[:, 1]
    truth = test[target].astype(int).to_numpy()
    auc = roc_auc_score(truth, probability) if len(set(truth)) > 1 else None
    top_cut = float(np.quantile(probability, 0.90))
    top_mask = probability >= top_cut

    # Deployment model: keep the newest 20% as an out-of-sample probability
    # calibration window. The base estimator therefore never sees those rows.
    deploy_cut = dates[max(0, int(len(dates) * 0.80) - 1)]
    deploy_fit = labelled[labelled["trade_date"] <= deploy_cut]
    deploy_cal = labelled[labelled["trade_date"] > deploy_cut]
    deploy_model = _fit_calibrated(deploy_fit, deploy_cal, features, target)

    latest_date = frame["trade_date"].max()
    latest = frame[frame["trade_date"] == latest_date].copy()
    latest[f"probability_{horizon}d"] = deploy_model.predict_proba(latest[features])[:, 1]
    forecast_columns = [
        "sector_code", "sector_name", "leader_code", "leader_name",
        "member_count", "coverage_ratio", "big_net_ratio",
        "positive_member_ratio", "inflow_days_3d", "inflow_days_5d",
        "rank_percentile", "rotation_state", f"probability_{horizon}d",
    ]
    forecast = latest[forecast_columns].sort_values(
        f"probability_{horizon}d", ascending=False
    ).to_dict("records")

    buckets = []
    bucket_frame = pd.DataFrame({"probability": probability, "truth": truth})
    bucket_frame["bucket"] = pd.cut(
        bucket_frame["probability"], bins=[0, .4, .5, .6, .7, 1], include_lowest=True
    )
    for bucket, values in bucket_frame.groupby("bucket", observed=True):
        buckets.append({
            "range": str(bucket), "samples": int(len(values)),
            "predicted_mean": float(values["probability"].mean()),
            "observed_rate": float(values["truth"].mean()),
        })
    return {
        "horizon": horizon,
        "label_rule": {
            "required_positive_days": math.ceil(horizon / 2),
            "future_big_net_amount_sum_positive": True,
            "future_mean_big_net_ratio_positive": True,
            "future_mean_positive_member_ratio_min": 0.50,
        },
        "dates": {
            "first_label": labelled["trade_date"].min().date().isoformat(),
            "last_label": labelled["trade_date"].max().date().isoformat(),
            "fit_end": pd.Timestamp(fit_end).date().isoformat(),
            "calibration_end": pd.Timestamp(calibration_end).date().isoformat(),
            "forecast_as_of": latest_date.date().isoformat(),
        },
        "samples": {"fit": len(fit), "calibration": len(calibration), "test": len(test)},
        "test": {
            "base_rate": float(truth.mean()),
            "auc": None if auc is None else float(auc),
            "brier": float(brier_score_loss(truth, probability)),
            "baseline_brier": float(brier_score_loss(truth, np.full_like(probability, truth.mean()))),
            "top_decile_threshold": top_cut,
            "top_decile_observed_rate": float(truth[top_mask].mean()),
            "top_decile_samples": int(top_mask.sum()),
            "calibration_buckets": buckets,
        },
        "forecast": forecast,
    }


def merge_forecasts(five: list[dict], seven: list[dict]) -> list[dict]:
    by_code = {str(row["sector_code"]): dict(row) for row in five}
    for row in seven:
        code = str(row["sector_code"])
        if code in by_code:
            by_code[code]["probability_7d"] = row["probability_7d"]
    output = []
    for row in by_code.values():
        p5 = float(row.get("probability_5d") or 0)
        p7 = float(row.get("probability_7d") or 0)
        row["cycle_probability"] = (p5 + p7) / 2
        row["confidence_band"] = "HIGH" if min(p5, p7) >= .70 else (
            "MEDIUM" if min(p5, p7) >= .58 else "WATCH"
        )
        output.append(row)
    return sorted(output, key=lambda row: row["cycle_probability"], reverse=True)


def _main_board(code: str) -> bool:
    return str(code).startswith(("000", "001", "002", "003", "600", "601", "603", "605"))


def build_stock_watchlist(ranking: list[dict], as_of: str) -> list[dict]:
    """Map high-probability sectors to low-position stocks in MQTT top 100.

    This is intentionally an observation layer.  It does not publish AB and
    does not alter the authoritative subscription pool.
    """
    from core.core_pool_opportunity_monitor import (
        load_mqtt_pool_targets,
        load_v52_history,
    )

    sector_probability = {
        str(row["sector_code"]): float(row["cycle_probability"])
        for row in ranking if float(row["cycle_probability"]) >= .65
    }
    sector_name = {str(row["sector_code"]): str(row["sector_name"]) for row in ranking}
    pool = load_mqtt_pool_targets()
    codes = [str(row["code"]) for row in pool]
    names = {str(row["code"]): str(row["name"]) for row in pool}
    histories = load_v52_history(codes, limit_days=5)
    membership = fetchall_dict(
        """SELECT stock_code,stock_name,sector_code FROM sector_stock_membership_daily
           WHERE trade_date=%s AND sector_type='tushare_industry'
             AND stock_code=ANY(%s)""",
        (as_of, codes),
    )
    member = {str(row["stock_code"]): str(row["sector_code"]) for row in membership}
    member_names = {
        str(row["stock_code"]): str(row.get("stock_name") or "") for row in membership
    }
    flows = fetchall_dict(
        """WITH days AS (
             SELECT DISTINCT trade_date FROM stock_l2_daily_features_current
             WHERE source_type='ClickHouse' AND trade_date<=%s
             ORDER BY trade_date DESC LIMIT 5
           )
           SELECT code,count(*) data_days,
                  sum(big_net_300k) big_net_5d,
                  sum(total_turnover) turnover_5d,
                  count(*) FILTER (WHERE big_net_300k>0) positive_days_5d,
                  avg(buy_amount_ratio) buy_ratio_5d,
                  (array_agg(big_net_300k ORDER BY trade_date DESC))[1] latest_big_net,
                  (array_agg(close_30m_net ORDER BY trade_date DESC))[1] latest_close_30m_net,
                  (array_agg(pct_chg ORDER BY trade_date DESC))[1] latest_pct_chg
           FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND completeness_status='COMPLETE'
             AND trade_date IN (SELECT trade_date FROM days) AND code=ANY(%s)
           GROUP BY code""",
        (as_of, codes),
    )
    flow_by_code = {str(row["code"]): row for row in flows}
    output = []
    for code in codes:
        sector_code = member.get(code)
        if sector_code not in sector_probability:
            continue
        history = histories.get(code, [])
        flow = flow_by_code.get(code)
        if not history or not flow:
            continue
        scores = [float(row["score"]) for row in history[-3:]]
        latest = history[-1]
        pma20 = float(latest["pma20"])
        score_rising = (
            len(scores) >= 3
            and scores[-1] >= scores[0]
            and scores[-1] >= 60
            and scores[-1] >= max(scores) - 5
        )
        big_net = float(flow.get("big_net_5d") or 0)
        turnover = float(flow.get("turnover_5d") or 0)
        big_ratio = big_net / turnover if turnover > 0 else 0
        reasons = []
        if not _main_board(code): reasons.append("no_main_board_permission")
        if not score_rising: reasons.append("v52_not_improving")
        if not (-10 <= pma20 <= 5): reasons.append("position_not_low")
        if int(flow.get("data_days") or 0) < 5: reasons.append("l2_history_incomplete")
        if int(flow.get("positive_days_5d") or 0) < 3 or big_net <= 0:
            reasons.append("stock_flow_not_persistent")
        if float(flow.get("latest_big_net") or 0) <= 0:
            reasons.append("latest_day_not_confirming")
        latest_big = float(flow.get("latest_big_net") or 0)
        close_net = float(flow.get("latest_close_30m_net") or 0)
        if close_net < 0 and abs(close_net) > abs(latest_big) * .75:
            reasons.append("late_session_flow_reversed")
        item = {
            "code": code,
            "name": (
                names.get(code) if names.get(code) and names.get(code) != code
                else member_names.get(code) or code
            ),
            "sector_code": sector_code, "sector_name": sector_name.get(sector_code, sector_code),
            "sector_cycle_probability": sector_probability[sector_code],
            "v52_scores": scores, "pma20": pma20,
            "big_net_5d": big_net, "big_net_ratio_5d": big_ratio,
            "positive_days_5d": int(flow.get("positive_days_5d") or 0),
            "buy_ratio_5d": float(flow.get("buy_ratio_5d") or 0),
            "latest_big_net": latest_big,
            "latest_close_30m_net": close_net,
            "latest_pct_chg": float(flow.get("latest_pct_chg") or 0),
            "status": "NEXT_CYCLE_WATCH" if not reasons else "RESERVE",
            "reasons": reasons,
        }
        item["ranking_score"] = (
            item["sector_cycle_probability"] * .50
            + min(max((scores[-1] - 50) / 40, 0), 1) * .20
            + min(max((big_ratio + .02) / .04, 0), 1) * .20
            + min(item["positive_days_5d"] / 5, 1) * .10
        )
        output.append(item)
    return sorted(
        output,
        key=lambda row: (row["status"] == "NEXT_CYCLE_WATCH", row["ranking_score"]),
        reverse=True,
    )


def render_report(payload: dict) -> str:
    lines = [
        "# 细粒度板块未来5～7日资金周期概率",
        "",
        f"- 数据截至：{payload['as_of']}",
        f"- 历史区间：{payload['history']['first_date']} 至 {payload['history']['last_date']}",
        f"- 交易日：{payload['history']['trade_days']}；行业：{payload['history']['sectors']}",
        "- 口径：预测未来板块大单主动成交持续净流入，不等同于识别真实账户身份。",
        "- 约束：预测日之后的数据只用于标签和留出验证，不进入当日特征。",
        "",
        "## 留出验证",
        "",
    ]
    for key in ("model_5d", "model_7d"):
        model = payload[key]
        test = model["test"]
        lines.append(
            f"- {model['horizon']}日：AUC {test['auc']:.3f}，Brier {test['brier']:.3f} "
            f"（基准 {test['baseline_brier']:.3f}），最高概率10%实测命中率 "
            f"{test['top_decile_observed_rate']:.1%} / 全样本 {test['base_rate']:.1%}。"
        )
    lines += ["", "## 下一周期优先板块", ""]
    for index, row in enumerate(payload["ranking"][:20], 1):
        lines.append(
            f"{index}. {row['sector_name']}：5日 {row['probability_5d']:.1%}，"
            f"7日 {row['probability_7d']:.1%}，{row['confidence_band']}；"
            f"当前大单比 {float(row.get('big_net_ratio') or 0):+.2%}，"
            f"广度 {float(row.get('positive_member_ratio') or 0):.1%}，"
            f"龙头 {row.get('leader_name') or row.get('leader_code') or '—'}。"
        )
    lines += ["", "## 前100低位个股观察层", ""]
    watched = [row for row in payload.get("stock_watchlist", []) if row["status"] == "NEXT_CYCLE_WATCH"]
    if not watched:
        lines.append("- 当前没有股票同时满足板块、个股资金、V5.2改善和低位条件。")
    for row in watched[:20]:
        lines.append(
            f"- {row['name']}({row['code']})｜{row['sector_name']} "
            f"{row['sector_cycle_probability']:.1%}｜V5.2 {row['v52_scores']}｜"
            f"MA20 {row['pma20']:+.1f}%｜5日大单净额 {row['big_net_5d']/10000:+.0f}万，"
            f"净入 {row['positive_days_5d']}/5日。"
        )
    lines += [
        "", "## 使用边界", "",
        "- 本结果先决定下周期优先研究方向，再在板块内挑低位个股；不是直接买入指令。",
        "- CPU、存储芯片等自定义主题目前只有19～34个交易日，暂不伪装成六个月概率。",
        "- 个股还必须经过位置、个股资金持续性、流动性和次日执行价格检查。",
    ]
    return "\n".join(lines) + "\n"


def run(write: bool = True) -> dict:
    rows = load_rows()
    frame, features = prepare_frame(rows)
    five_frame = attach_target(frame, 5)
    seven_frame = attach_target(frame, 7)
    model_5d = fit_evaluate_forecast(five_frame, features, 5)
    model_7d = fit_evaluate_forecast(seven_frame, features, 7)
    ranking = merge_forecasts(model_5d["forecast"], model_7d["forecast"])
    as_of = frame["trade_date"].max().date().isoformat()
    stock_watchlist = build_stock_watchlist(ranking, as_of)
    payload = {
        "status": "complete",
        "as_of": as_of,
        "history": {
            "first_date": frame["trade_date"].min().date().isoformat(),
            "last_date": frame["trade_date"].max().date().isoformat(),
            "trade_days": int(frame["trade_date"].nunique()),
            "sectors": int(frame["sector_code"].nunique()),
            "rows": int(len(frame)),
        },
        "model_5d": model_5d,
        "model_7d": model_7d,
        "ranking": ranking,
        "stock_watchlist": stock_watchlist,
        "protected_core_modified": False,
    }
    if write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        REPORT.write_text(render_report(payload), encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument("--match", default="")
    parser.add_argument("--watch-only", action="store_true")
    args = parser.parse_args()
    payload = run(write=not args.dry_run)
    ranking = payload["ranking"]
    if args.match:
        keywords = [item.strip().casefold() for item in args.match.split(",") if item.strip()]
        ranking = [
            row for row in ranking
            if any(word in str(row.get("sector_name") or "").casefold() for word in keywords)
        ]
    compact = {
        "status": payload["status"], "as_of": payload["as_of"],
        "history": payload["history"],
        "test_5d": payload["model_5d"]["test"],
        "test_7d": payload["model_7d"]["test"],
        "ranking": ranking[: max(1, args.top)],
        "stock_watchlist": payload["stock_watchlist"][:20],
    }
    if args.watch_only:
        confirmed = [
            row for row in payload["stock_watchlist"]
            if row["status"] == "NEXT_CYCLE_WATCH"
        ]
        reserves = [
            row for row in payload["stock_watchlist"]
            if row["status"] == "RESERVE"
        ]
        compact = {
            "as_of": payload["as_of"],
            "confirmed": confirmed,
            "reserve_count": len(reserves),
        }
    print(json.dumps(compact, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
