# -*- coding: utf-8 -*-
"""Adversarial walk-forward audit for sector_cycle_forecast.

This module is research-only.  It neither changes the production forecast
service nor any V5.2/V6.2/ZB code.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.metrics import brier_score_loss, roc_auc_score

from core.l2_pg import fetchall_dict
from services.sector_cycle_forecast import (
    ROOT,
    _fit_calibrated,
    load_rows,
    prepare_frame,
)


OUTPUT = ROOT / "data" / "strategy_replay" / "sector_cycle_forecast_audit.json"
REPORT = OUTPUT.with_suffix(".md")


def attach_custom_target(frame: pd.DataFrame, horizon: int, breadth_min: float = .50,
                         positive_days: int | None = None) -> pd.DataFrame:
    output = frame.copy()
    grouped = output.groupby("sector_code", group_keys=False)
    big_ratio = pd.concat(
        [grouped["big_net_ratio"].shift(-step) for step in range(1, horizon + 1)], axis=1
    )
    big_amount = pd.concat(
        [grouped["big_net_amount"].shift(-step) for step in range(1, horizon + 1)], axis=1
    )
    breadth = pd.concat(
        [grouped["positive_member_ratio"].shift(-step) for step in range(1, horizon + 1)], axis=1
    )
    complete = (
        big_ratio.notna().sum(axis=1).eq(horizon)
        & big_amount.notna().sum(axis=1).eq(horizon)
        & breadth.notna().sum(axis=1).eq(horizon)
    )
    required = positive_days or math.ceil(horizon / 2)
    target_name = f"target_{horizon}d"
    target = (
        (big_amount.gt(0).sum(axis=1) >= required)
        & (big_amount.sum(axis=1) > 0)
        & (big_ratio.mean(axis=1) > 0)
        & (breadth.mean(axis=1) >= breadth_min)
    )
    output[target_name] = np.where(complete, target.astype(int), np.nan)
    matured = output.groupby("sector_code")[target_name].shift(horizon)
    output[f"sector_prior_{horizon}d"] = matured.groupby(output["sector_code"]).transform(
        lambda values: values.expanding(min_periods=5).mean()
    )
    return output


def walk_forward(frame: pd.DataFrame, features: list[str], horizon: int,
                 target_name: str | None = None) -> pd.DataFrame:
    target = target_name or f"target_{horizon}d"
    labelled = frame[frame[target].notna()].copy()
    all_dates = sorted(frame["trade_date"].unique())
    labelled_dates = sorted(labelled["trade_date"].unique())
    start_index = max(60, int(len(labelled_dates) * .45))
    prediction_dates = labelled_dates[start_index:]
    months = sorted({pd.Timestamp(day).to_period("M") for day in prediction_dates})
    output = []
    for month in months:
        block_dates = [day for day in prediction_dates if pd.Timestamp(day).to_period("M") == month]
        first = block_dates[0]
        first_position = all_dates.index(first)
        if first_position <= horizon + 25:
            continue
        mature_cut = all_dates[first_position - horizon]
        training = labelled[labelled["trade_date"] <= mature_cut].copy()
        train_dates = sorted(training["trade_date"].unique())
        calibration_cut = train_dates[max(20, int(len(train_dates) * .78)) - 1]
        fit = training[training["trade_date"] <= calibration_cut]
        calibration = training[training["trade_date"] > calibration_cut]
        if fit[target].nunique() < 2 or calibration[target].nunique() < 2:
            continue
        model = _fit_calibrated(fit, calibration, features, target)
        block = labelled[labelled["trade_date"].isin(block_dates)].copy()
        block["probability"] = model.predict_proba(block[features])[:, 1]
        block["training_mature_cut"] = mature_cut
        output.append(block[[
            "trade_date", "sector_code", "sector_name", target,
            "probability", "training_mature_cut",
        ]])
    if not output:
        raise RuntimeError("walk-forward produced no predictions")
    return pd.concat(output, ignore_index=True)


def prediction_metrics(predictions: pd.DataFrame, horizon: int,
                       target_name: str | None = None) -> dict:
    target = target_name or f"target_{horizon}d"
    truth = predictions[target].astype(int).to_numpy()
    probability = predictions["probability"].to_numpy()
    top_parts, bottom_parts = [], []
    for _, day in predictions.groupby("trade_date"):
        size = max(1, math.ceil(len(day) * .10))
        ordered = day.sort_values("probability", ascending=False)
        top_parts.append(ordered.head(size))
        bottom_parts.append(ordered.tail(size))
    top = pd.concat(top_parts)
    bottom = pd.concat(bottom_parts)
    monthly = []
    for month, values in predictions.groupby(predictions["trade_date"].dt.to_period("M")):
        month_top = []
        for _, day in values.groupby("trade_date"):
            size = max(1, math.ceil(len(day) * .10))
            month_top.append(day.nlargest(size, "probability"))
        month_top = pd.concat(month_top)
        monthly.append({
            "month": str(month), "samples": int(len(values)),
            "base_rate": float(values[target].mean()),
            "daily_top_decile_rate": float(month_top[target].mean()),
            "lift": float(month_top[target].mean() - values[target].mean()),
        })
    return {
        "samples": int(len(predictions)),
        "first_date": predictions["trade_date"].min().date().isoformat(),
        "last_date": predictions["trade_date"].max().date().isoformat(),
        "base_rate": float(truth.mean()),
        "auc": float(roc_auc_score(truth, probability)),
        "brier": float(brier_score_loss(truth, probability)),
        "baseline_brier": float(brier_score_loss(truth, np.full(len(truth), truth.mean()))),
        "daily_top_decile_rate": float(top[target].mean()),
        "daily_top_decile_lift": float(top[target].mean() - truth.mean()),
        "daily_bottom_decile_rate": float(bottom[target].mean()),
        "monthly": monthly,
    }


def load_sector_returns() -> pd.DataFrame:
    rows = fetchall_dict(
        """SELECT f.trade_date,m.sector_code,
                  avg(f.pct_chg) avg_pct_chg,
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY f.pct_chg) median_pct_chg
           FROM stock_l2_daily_features_current f
           JOIN sector_stock_membership_daily m
             ON m.trade_date=f.trade_date AND m.stock_code=f.code
            AND m.sector_type='tushare_industry'
           WHERE f.source_type='ClickHouse' AND f.completeness_status='COMPLETE'
             AND f.pct_chg IS NOT NULL
           GROUP BY f.trade_date,m.sector_code
           ORDER BY f.trade_date,m.sector_code"""
    )
    result = pd.DataFrame(rows)
    result["trade_date"] = pd.to_datetime(result["trade_date"])
    result["avg_pct_chg"] = pd.to_numeric(result["avg_pct_chg"], errors="coerce") / 100
    result["median_pct_chg"] = pd.to_numeric(result["median_pct_chg"], errors="coerce") / 100
    result = result.sort_values(["sector_code", "trade_date"])
    grouped = result.groupby("sector_code", group_keys=False)
    for horizon in (3, 5, 7):
        future = pd.concat(
            [grouped["avg_pct_chg"].shift(-step) for step in range(1, horizon + 1)], axis=1
        )
        result[f"future_return_{horizon}d"] = (
            (1 + future).prod(axis=1, min_count=horizon) - 1
        )
    return result


def crosscheck_return_source() -> dict:
    rows = fetchall_dict(
        """WITH ch AS (
             SELECT trade_date,
                    percentile_cont(0.5) WITHIN GROUP (ORDER BY pct_chg) ch_median
             FROM stock_l2_daily_features_current
             WHERE source_type='ClickHouse' AND completeness_status='COMPLETE'
               AND pct_chg IS NOT NULL
             GROUP BY trade_date
           )
           SELECT ch.trade_date,ch.ch_median,t.median_pct_chg tushare_median
           FROM ch JOIN market_breadth_daily t USING(trade_date)
           WHERE t.completeness_status='COMPLETE'
           ORDER BY ch.trade_date"""
    )
    frame = pd.DataFrame(rows)
    if frame.empty:
        return {"status": "missing"}
    ch = pd.to_numeric(frame["ch_median"], errors="coerce")
    ts = pd.to_numeric(frame["tushare_median"], errors="coerce")
    valid = ch.notna() & ts.notna()
    delta = (ch[valid] - ts[valid]).abs()
    return {
        "status": "complete", "days": int(valid.sum()),
        "first_date": pd.to_datetime(frame.loc[valid, "trade_date"]).min().date().isoformat(),
        "last_date": pd.to_datetime(frame.loc[valid, "trade_date"]).max().date().isoformat(),
        "correlation": float(ch[valid].corr(ts[valid])),
        "mean_absolute_error_pct": float(delta.mean()),
        "max_absolute_error_pct": float(delta.max()),
    }


def add_price_context(frame: pd.DataFrame, returns: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    current = returns[[
        "trade_date", "sector_code", "avg_pct_chg", "median_pct_chg",
        "future_return_3d", "future_return_5d", "future_return_7d",
    ]].copy()
    output = frame.merge(current, on=["trade_date", "sector_code"], how="left")
    output["market_avg_return_1d"] = output.groupby("trade_date")["avg_pct_chg"].transform("mean")
    output["relative_return_1d"] = output["avg_pct_chg"] - output["market_avg_return_1d"]
    output = output.sort_values(["sector_code", "trade_date"]).reset_index(drop=True)
    grouped = output.groupby("sector_code", group_keys=False)
    price_features = ["avg_pct_chg", "relative_return_1d", "market_avg_return_1d"]
    for column in ("avg_pct_chg", "relative_return_1d"):
        for window in (3, 5, 10):
            name = f"{column}_mean_{window}d"
            output[name] = grouped[column].transform(
                lambda values, w=window: values.rolling(w, min_periods=max(2, w // 2)).mean()
            )
            price_features.append(name)
    for window in (5, 10):
        name = f"return_volatility_{window}d"
        output[name] = grouped["avg_pct_chg"].transform(
            lambda values, w=window: values.rolling(w, min_periods=max(3, w // 2)).std()
        )
        price_features.append(name)
    output["flow_price_divergence"] = output["big_net_ratio"] - output["relative_return_1d"]
    price_features.append("flow_price_divergence")
    return output, price_features


def attach_return_target(frame: pd.DataFrame, horizon: int, kind: str) -> tuple[pd.DataFrame, str]:
    output = frame.copy()
    future = f"future_return_{horizon}d"
    if kind == "absolute_up":
        target = output[future] > 0
    elif kind == "relative_up":
        cross_median = output.groupby("trade_date")[future].transform("median")
        target = output[future] > cross_median
    elif kind == "flow_and_absolute_up":
        target = (output[f"target_{horizon}d"] == 1) & (output[future] > 0)
    else:
        raise ValueError(kind)
    target_name = f"target_{kind}_{horizon}d"
    output[target_name] = np.where(output[future].notna(), target.astype(int), np.nan)
    matured = output.groupby("sector_code")[target_name].shift(horizon)
    prior_name = f"sector_prior_{kind}_{horizon}d"
    output[prior_name] = matured.groupby(output["sector_code"]).transform(
        lambda values: values.expanding(min_periods=5).mean()
    )
    return output, prior_name


def return_linkage(predictions: pd.DataFrame, returns: pd.DataFrame, horizon: int) -> dict:
    column = f"future_return_{horizon}d"
    merged = predictions.merge(
        returns[["trade_date", "sector_code", column]],
        on=["trade_date", "sector_code"], how="inner",
    ).dropna(subset=[column])
    top_parts, middle_parts, bottom_parts = [], [], []
    for _, day in merged.groupby("trade_date"):
        size = max(1, math.ceil(len(day) * .10))
        ordered = day.sort_values("probability", ascending=False)
        top_parts.append(ordered.head(size))
        bottom_parts.append(ordered.tail(size))
        middle_parts.append(ordered.iloc[size:-size] if len(ordered) > size * 2 else ordered.iloc[0:0])
    top = pd.concat(top_parts)
    bottom = pd.concat(bottom_parts)
    middle = pd.concat(middle_parts)
    correlation = spearmanr(merged["probability"], merged[column], nan_policy="omit")
    return {
        "samples": int(len(merged)),
        "spearman_probability_vs_return": float(correlation.statistic),
        "top_decile_avg_return": float(top[column].mean()),
        "top_decile_positive_rate": float((top[column] > 0).mean()),
        "middle_avg_return": float(middle[column].mean()),
        "bottom_decile_avg_return": float(bottom[column].mean()),
        "top_minus_all_return": float(top[column].mean() - merged[column].mean()),
        "top_minus_bottom_return": float(top[column].mean() - bottom[column].mean()),
    }


def conditional_flow_return(predictions: pd.DataFrame, returns: pd.DataFrame,
                            horizon: int) -> dict:
    column = f"future_return_{horizon}d"
    context = returns[["trade_date", "sector_code", "avg_pct_chg", column]].copy()
    market = context.groupby("trade_date", as_index=False)["avg_pct_chg"].mean()
    market = market.sort_values("trade_date")
    market["market_return_5d"] = market["avg_pct_chg"].rolling(5, min_periods=5).sum()
    context = context.sort_values(["sector_code", "trade_date"])
    context["sector_return_5d"] = context.groupby("sector_code")["avg_pct_chg"].transform(
        lambda values: values.rolling(5, min_periods=5).sum()
    )
    merged = predictions.merge(
        context[["trade_date", "sector_code", column, "sector_return_5d"]],
        on=["trade_date", "sector_code"], how="inner",
    ).merge(market[["trade_date", "market_return_5d"]], on="trade_date", how="left")
    merged = merged.dropna(subset=[column, "sector_return_5d", "market_return_5d"])
    top_parts = []
    for _, day in merged.groupby("trade_date"):
        top_parts.append(day.nlargest(max(1, math.ceil(len(day) * .10)), "probability"))
    top = pd.concat(top_parts)
    masks = {
        "all_top": pd.Series(True, index=top.index),
        "market_5d_up": top["market_return_5d"] > 0,
        "market_5d_down": top["market_return_5d"] <= 0,
        "not_preheated": top["sector_return_5d"].between(-.07, .03),
        "market_up_and_not_preheated": (
            (top["market_return_5d"] > 0)
            & top["sector_return_5d"].between(-.07, .03)
        ),
    }
    output = {}
    for name, mask in masks.items():
        values = top[mask]
        output[name] = {
            "samples": int(len(values)),
            "avg_future_return": float(values[column].mean()) if len(values) else None,
            "positive_rate": float((values[column] > 0).mean()) if len(values) else None,
        }
    return output


def feature_sets(features: list[str], horizon: int) -> dict[str, list[str]]:
    prior = f"sector_prior_{horizon}d"
    raw = [name for name in features if "_mean_" not in name and "_delta_" not in name]
    return {
        "full": features + [prior],
        "without_sector_prior": features,
        "current_day_only": raw,
    }


def run(write: bool = True) -> dict:
    frame, features = prepare_frame(load_rows())
    returns = load_sector_returns()
    models = {}
    return_models = {}
    for horizon in (5, 7):
        targeted = attach_custom_target(frame, horizon)
        variants = {}
        full_predictions = None
        for name, columns in feature_sets(features, horizon).items():
            predictions = walk_forward(targeted, columns, horizon)
            variants[name] = prediction_metrics(predictions, horizon)
            if name == "full":
                full_predictions = predictions
        variants["return_linkage"] = return_linkage(full_predictions, returns, horizon)
        variants["conditional_return"] = conditional_flow_return(
            full_predictions, returns, horizon
        )
        models[f"{horizon}d"] = variants

        price_frame, price_features = add_price_context(targeted, returns)
        return_variants = {}
        for kind in ("absolute_up", "relative_up", "flow_and_absolute_up"):
            return_frame, prior_name = attach_return_target(price_frame, horizon, kind)
            target_name = f"target_{kind}_{horizon}d"
            columns = features + price_features + [prior_name]
            predictions = walk_forward(
                return_frame, columns, horizon, target_name=target_name
            )
            return_variants[kind] = {
                "classification": prediction_metrics(
                    predictions, horizon, target_name=target_name
                ),
                "return_linkage": return_linkage(predictions, returns, horizon),
            }
        return_models[f"{horizon}d"] = return_variants

    sensitivity = {}
    for breadth in (.45, .50, .55):
        for horizon in (5, 7):
            targeted = attach_custom_target(frame, horizon, breadth_min=breadth)
            predictions = walk_forward(
                targeted, feature_sets(features, horizon)["full"], horizon
            )
            sensitivity[f"{horizon}d_breadth_{breadth:.2f}"] = prediction_metrics(
                predictions, horizon
            )
    for horizon, positive in ((5, 4), (7, 5)):
        targeted = attach_custom_target(frame, horizon, positive_days=positive)
        predictions = walk_forward(
            targeted, feature_sets(features, horizon)["full"], horizon
        )
        sensitivity[f"{horizon}d_strict_days_{positive}"] = prediction_metrics(
            predictions, horizon
        )

    payload = {
        "status": "complete",
        "history": {
            "first_date": frame["trade_date"].min().date().isoformat(),
            "last_date": frame["trade_date"].max().date().isoformat(),
            "trade_days": int(frame["trade_date"].nunique()),
            "sectors": int(frame["sector_code"].nunique()),
        },
        "walk_forward": models,
        "return_models": return_models,
        "sensitivity": sensitivity,
        "return_source_crosscheck": crosscheck_return_source(),
        "core_modified": False,
    }
    if write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        REPORT.write_text(render(payload), encoding="utf-8")
    return payload


def render(payload: dict) -> str:
    lines = ["# 板块5～7日资金周期预测：对抗性验收", ""]
    for horizon in ("5d", "7d"):
        result = payload["walk_forward"][horizon]
        full = result["full"]
        link = result["return_linkage"]
        lines += [
            f"## {horizon}", "",
            f"- 滚动期：{full['first_date']} 至 {full['last_date']}，样本 {full['samples']}",
            f"- AUC {full['auc']:.3f}；Brier {full['brier']:.3f}，基准 {full['baseline_brier']:.3f}",
            f"- 每日前10%资金命中 {full['daily_top_decile_rate']:.1%}，基础 {full['base_rate']:.1%}，提升 {full['daily_top_decile_lift']:+.1%}",
            f"- 前10%未来收益 {link['top_decile_avg_return']:+.2%}，全样本超额 {link['top_minus_all_return']:+.2%}，相对后10% {link['top_minus_bottom_return']:+.2%}",
            "",
            "### 月度", "",
        ]
        for month in full["monthly"]:
            lines.append(
                f"- {month['month']}：前10% {month['daily_top_decile_rate']:.1%}，"
                f"基础 {month['base_rate']:.1%}，提升 {month['lift']:+.1%}"
            )
        lines.append("")
        lines += ["### 看涨/相对收益模型", ""]
        for kind, values in payload["return_models"][horizon].items():
            metric = values["classification"]
            link = values["return_linkage"]
            lines.append(
                f"- {kind}：AUC {metric['auc']:.3f}，每日前10%命中 "
                f"{metric['daily_top_decile_rate']:.1%}；前10%未来收益 "
                f"{link['top_decile_avg_return']:+.2%}，相对全样本 "
                f"{link['top_minus_all_return']:+.2%}。"
            )
        lines.append("")
    lines += [
        "## 结论边界", "",
        "- 滚动训练每月只使用当时已成熟的未来标签。",
        "- 日内横截面前10%才对应真实使用方式；全局前10%不再作为主要结论。",
        "- 板块资金命中和板块收益分别验证，不能互相替代。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    payload = run(write=True)
    compact = {
        "status": payload["status"],
        "history": payload["history"],
        "walk_forward": payload["walk_forward"],
        "return_models": payload["return_models"],
        "sensitivity": payload["sensitivity"],
    }
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
