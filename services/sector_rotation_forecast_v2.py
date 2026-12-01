# -*- coding: utf-8 -*-
"""V2 fine-sector forecast: predict actual next-7-session rotation leaders.

Research-only and intentionally isolated from V5.2/V6.2/ZB production code.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from core.l2_pg import fetchall_dict
from services.sector_cycle_forecast import ROOT, load_rows, prepare_frame
from services.sector_cycle_forecast_audit import add_price_context, load_sector_returns
from services.sector_cycle_hit_rate_audit import wilson


OUTPUT = ROOT / "data" / "strategy_replay" / "sector_rotation_forecast_v2.json"
REPORT = OUTPUT.with_suffix(".md")
HORIZON = 7
MIN_MEMBERS = 10
MIN_COVERAGE = .90
MIN_BREADTH = .50
MAX_TOP1_CONCENTRATION = .55
MAX_TOP3_CONCENTRATION = .85
MIN_TURNOVER_PERCENTILE = .30


def load_market_context() -> pd.DataFrame:
    rows = fetchall_dict(
        """SELECT trade_date,regime_score,advance_ratio,median_pct_chg,
                  positive_flow_ratio,net_active_ratio,big_net_ratio
           FROM market_regime_daily ORDER BY trade_date"""
    )
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    for column in frame.columns:
        if column != "trade_date":
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.sort_values("trade_date")
    for column in ("regime_score", "advance_ratio", "positive_flow_ratio", "big_net_ratio"):
        frame[f"market_{column}_mean_3d"] = frame[column].rolling(3, min_periods=2).mean()
        frame[f"market_{column}_mean_5d"] = frame[column].rolling(5, min_periods=3).mean()
    # Raw market columns share names with sector-level features. Prefix them
    # before the date merge so pandas does not replace the sector feature with
    # ambiguous _x/_y columns.
    frame = frame.rename(columns={
        column: f"market_current_{column}"
        for column in (
            "regime_score", "advance_ratio", "median_pct_chg",
            "positive_flow_ratio", "net_active_ratio", "big_net_ratio",
        )
        if column in frame.columns
    })
    return frame


def _future_matrix(frame: pd.DataFrame, column: str) -> pd.DataFrame:
    grouped = frame.groupby("sector_code", sort=False)[column]
    return pd.concat(
        [grouped.shift(-step) for step in range(1, HORIZON + 1)], axis=1
    )


def add_effective_rotation_labels(frame: pd.DataFrame) -> pd.DataFrame:
    """Create liquidity-, breadth- and concentration-aware rotation labels."""
    output = frame.copy()
    output["turnover_percentile"] = output.groupby("trade_date")["total_turnover"].rank(pct=True)
    output["eligible_sector"] = (
        (output["member_count"] >= MIN_MEMBERS)
        & (output["coverage_ratio"] >= MIN_COVERAGE)
        & (output["turnover_percentile"] >= MIN_TURNOVER_PERCENTILE)
        & (output["top1_concentration"].fillna(1.0) <= MAX_TOP1_CONCENTRATION)
        & (output["top3_concentration"].fillna(1.0) <= MAX_TOP3_CONCENTRATION)
    )

    # Today's effective rank uses both absolute capacity and relative intensity.
    for source, target in (
        ("big_net_amount", "current_amount_pct"),
        ("big_net_ratio", "current_ratio_pct"),
        ("positive_member_ratio", "current_breadth_pct"),
        ("total_turnover", "current_liquidity_pct"),
    ):
        output[target] = output.groupby("trade_date")[source].rank(pct=True)
    output["current_effective_score"] = (
        .45 * output["current_amount_pct"]
        + .25 * output["current_ratio_pct"]
        + .20 * output["current_breadth_pct"]
        + .10 * output["current_liquidity_pct"]
    ).where(output["eligible_sector"])
    output["current_effective_rank"] = output.groupby("trade_date")[
        "current_effective_score"
    ].rank(ascending=False, method="min")

    amounts = _future_matrix(output, "big_net_amount")
    turnovers = _future_matrix(output, "total_turnover")
    breadth = _future_matrix(output, "positive_member_ratio")
    top1 = _future_matrix(output, "top1_concentration")
    top3 = _future_matrix(output, "top3_concentration")
    complete = (
        amounts.notna().sum(axis=1).eq(HORIZON)
        & turnovers.notna().sum(axis=1).eq(HORIZON)
        & breadth.notna().sum(axis=1).eq(HORIZON)
    )
    output["future_big_net_amount_7d"] = amounts.sum(axis=1).where(complete)
    output["future_turnover_7d"] = turnovers.sum(axis=1).where(complete)
    output["future_big_net_ratio_7d"] = (
        output["future_big_net_amount_7d"]
        / output["future_turnover_7d"].replace(0, np.nan)
    )
    output["future_breadth_7d"] = breadth.mean(axis=1).where(complete)
    output["future_top1_concentration_7d"] = top1.mean(axis=1).where(complete)
    output["future_top3_concentration_7d"] = top3.mean(axis=1).where(complete)

    for source, target in (
        ("future_big_net_amount_7d", "future_amount_pct"),
        ("future_big_net_ratio_7d", "future_ratio_pct"),
        ("future_breadth_7d", "future_breadth_pct"),
        ("future_turnover_7d", "future_liquidity_pct"),
    ):
        output[target] = output.groupby("trade_date")[source].rank(pct=True)
    future_quality = (
        complete
        & (output["member_count"] >= MIN_MEMBERS)
        & (output["future_liquidity_pct"] >= MIN_TURNOVER_PERCENTILE)
        & (output["future_big_net_amount_7d"] > 0)
        & (output["future_breadth_7d"] >= MIN_BREADTH)
        & (output["future_top1_concentration_7d"] <= MAX_TOP1_CONCENTRATION)
        & (output["future_top3_concentration_7d"] <= MAX_TOP3_CONCENTRATION)
    )
    output["future_effective_score_7d"] = (
        .45 * output["future_amount_pct"]
        + .25 * output["future_ratio_pct"]
        + .20 * output["future_breadth_pct"]
        + .10 * output["future_liquidity_pct"]
    ).where(future_quality)
    output["realized_rank_7d"] = output.groupby("trade_date")[
        "future_effective_score_7d"
    ].rank(ascending=False, method="min")
    return output


def prepare_dataset() -> tuple[pd.DataFrame, list[str]]:
    base, l2_features = prepare_frame(load_rows())
    returns = load_sector_returns()
    enriched, price_features = add_price_context(base, returns)
    market = load_market_context()
    market_features = []
    if not market.empty:
        market_features = [column for column in market.columns if column != "trade_date"]
        enriched = enriched.merge(market, on="trade_date", how="left")

    enriched = add_effective_rotation_labels(enriched)
    future_return = enriched["future_return_7d"]
    future_relative_median = enriched.groupby("trade_date")["future_return_7d"].transform("median")
    complete = (
        enriched["eligible_sector"]
        & enriched["realized_rank_7d"].notna()
        & future_return.notna()
    )
    definitions = {
        "rotation_top10": enriched["realized_rank_7d"] <= 10,
        "emerging_top10": (
            (enriched["realized_rank_7d"] <= 10)
            & (enriched["current_effective_rank"] > 10)
        ),
        "bullish_rotation": (
            (enriched["realized_rank_7d"] <= 10)
            & (future_return > 0)
            & (future_return > future_relative_median)
        ),
    }
    for name, values in definitions.items():
        target = f"target_{name}"
        enriched[target] = np.where(complete, values.astype(int), np.nan)
        matured = enriched.groupby("sector_code")[target].shift(HORIZON)
        prior = f"prior_{name}"
        enriched[prior] = matured.groupby(enriched["sector_code"]).transform(
            lambda series: series.expanding(min_periods=5).mean()
        )

    # Explicit acceleration/underreaction features; all are available at t.
    enriched["rank_acceleration_3v5"] = (
        enriched["rank_change_3d"] - enriched["rank_change_5d"]
    )
    enriched["breadth_flow_gap"] = (
        enriched["positive_member_ratio"]
        - enriched.groupby("trade_date")["big_net_ratio"].rank(pct=True)
    )
    enriched["underreaction_5d"] = (
        enriched["big_net_ratio_mean_5d"] - enriched["avg_pct_chg_mean_5d"]
    )
    engineered = [
        "rank_acceleration_3v5", "breadth_flow_gap", "underreaction_5d",
        "turnover_percentile", "current_effective_score", "current_effective_rank",
    ]
    return enriched, l2_features + price_features + market_features + engineered


def fit_model(train: pd.DataFrame, calibration: pd.DataFrame, features: list[str],
              target: str, model_name: str):
    if model_name == "logistic":
        base = Pipeline([
            ("impute", SimpleImputer(strategy="median", add_indicator=True)),
            ("scale", StandardScaler()),
            ("model", LogisticRegression(
                C=.25, max_iter=3000, class_weight="balanced", random_state=42
            )),
        ])
    elif model_name == "hist_gradient":
        base = Pipeline([
            ("impute", SimpleImputer(strategy="median", add_indicator=True)),
            ("model", HistGradientBoostingClassifier(
                learning_rate=.04, max_iter=180, max_depth=3,
                min_samples_leaf=60, l2_regularization=1.0,
                class_weight="balanced", random_state=42,
            )),
        ])
    else:
        raise ValueError(model_name)
    base.fit(train[features], train[target].astype(int))
    calibrated = CalibratedClassifierCV(FrozenEstimator(base), method="sigmoid")
    calibrated.fit(calibration[features], calibration[target].astype(int))
    return calibrated


def walk_forward(frame: pd.DataFrame, features: list[str], target: str,
                 model_name: str) -> pd.DataFrame:
    labelled = frame[frame[target].notna()].copy()
    all_dates = sorted(frame["trade_date"].unique())
    dates = sorted(labelled["trade_date"].unique())
    prediction_dates = dates[max(60, int(len(dates) * .45)):]
    output = []
    for month in sorted({pd.Timestamp(day).to_period("M") for day in prediction_dates}):
        block_dates = [day for day in prediction_dates if pd.Timestamp(day).to_period("M") == month]
        first = block_dates[0]
        mature_cut = all_dates[all_dates.index(first) - HORIZON]
        historical = labelled[labelled["trade_date"] <= mature_cut]
        history_dates = sorted(historical["trade_date"].unique())
        split = history_dates[max(20, int(len(history_dates) * .78)) - 1]
        train = historical[historical["trade_date"] <= split]
        calibration = historical[historical["trade_date"] > split]
        if train[target].nunique() < 2 or calibration[target].nunique() < 2:
            continue
        model = fit_model(train, calibration, features, target, model_name)
        block = labelled[labelled["trade_date"].isin(block_dates)].copy()
        block["probability"] = model.predict_proba(block[features])[:, 1]
        output.append(block[[
            "trade_date", "sector_code", "sector_name", "sector_rank",
            "current_effective_rank",
            "realized_rank_7d", "future_return_7d", target, "probability",
        ]])
    if not output:
        raise RuntimeError(f"no walk-forward predictions for {target}/{model_name}")
    return pd.concat(output, ignore_index=True)


def non_overlapping(dates: list[pd.Timestamp]) -> list[pd.Timestamp]:
    return dates[::HORIZON]


def metrics(predictions: pd.DataFrame, target: str) -> dict:
    if target == "target_emerging_top10":
        # The operational universe must match the label: a sector that is
        # already in today's top ten cannot be called an emerging rotation.
        predictions = predictions[predictions["current_effective_rank"] > 10].copy()
    truth = predictions[target].astype(int)
    probability = predictions["probability"]
    daily = {1: [], 3: [], 5: []}
    daily_actual_rank = {1: [], 3: [], 5: []}
    for _, values in predictions.groupby("trade_date"):
        ordered = values.sort_values("probability", ascending=False)
        for count in daily:
            selected = ordered.head(count)
            daily[count].append(int(selected[target].any()))
            daily_actual_rank[count].append(int((selected["realized_rank_7d"] <= 10).any()))
    cycle_dates = non_overlapping(sorted(predictions["trade_date"].unique()))
    cycles = predictions[predictions["trade_date"].isin(cycle_dates)]
    cycle_hits = {1: [], 3: [], 5: []}
    cycle_top5 = {1: [], 3: [], 5: []}
    for _, values in cycles.groupby("trade_date"):
        ordered = values.sort_values("probability", ascending=False)
        for count in cycle_hits:
            selected = ordered.head(count)
            cycle_hits[count].append(int(selected[target].any()))
            cycle_top5[count].append(int((selected["realized_rank_7d"] <= 5).any()))
    intervals = {}
    for count, values in cycle_hits.items():
        success = sum(values)
        low, high = wilson(success, len(values))
        intervals[f"top{count}"] = {
            "successes": success, "cycles": len(values), "rate": success / len(values),
            "wilson_95_low": low, "wilson_95_high": high,
        }
    return {
        "samples": int(len(predictions)),
        "oos_first": predictions["trade_date"].min().date().isoformat(),
        "oos_last": predictions["trade_date"].max().date().isoformat(),
        "base_rate": float(truth.mean()),
        "auc": float(roc_auc_score(truth, probability)),
        "brier": float(brier_score_loss(truth, probability)),
        "baseline_brier": float(brier_score_loss(truth, np.full(len(truth), truth.mean()))),
        "overlapping_daily_any_target": {f"top{k}": float(np.mean(v)) for k, v in daily.items()},
        "overlapping_daily_any_actual_top10": {
            f"top{k}": float(np.mean(v)) for k, v in daily_actual_rank.items()
        },
        "independent_cycle_any_target": intervals,
        "independent_cycle_any_actual_top5": {
            f"top{k}": float(np.mean(v)) for k, v in cycle_top5.items()
        },
    }


def deploy_forecast(frame: pd.DataFrame, features: list[str], target: str,
                    model_name: str) -> list[dict]:
    labelled = frame[frame[target].notna()].copy()
    dates = sorted(labelled["trade_date"].unique())
    split = dates[int(len(dates) * .80) - 1]
    train = labelled[labelled["trade_date"] <= split]
    calibration = labelled[labelled["trade_date"] > split]
    model = fit_model(train, calibration, features, target, model_name)
    latest = frame[frame["trade_date"] == frame["trade_date"].max()].copy()
    latest["probability"] = model.predict_proba(latest[features])[:, 1]
    latest = latest[latest["eligible_sector"]].copy()
    if target == "target_emerging_top10":
        latest = latest[latest["current_effective_rank"] > 10].copy()
    columns = [
        "sector_code", "sector_name", "sector_rank", "current_effective_rank",
        "member_count", "total_turnover", "top1_concentration", "top3_concentration",
        "big_net_ratio",
        "positive_member_ratio", "rank_change_3d", "inflow_days_5d",
        "avg_pct_chg_mean_5d", "probability",
    ]
    return latest.nlargest(15, "probability")[columns].to_dict("records")


def run(write: bool = True) -> dict:
    frame, common_features = prepare_dataset()
    targets = ["rotation_top10", "emerging_top10", "bullish_rotation"]
    results = {}
    forecasts = {}
    selected_models = {}
    for name in targets:
        target = f"target_{name}"
        features = common_features + [f"prior_{name}"]
        variants = {}
        predictions_by_model = {}
        for model_name in ("logistic", "hist_gradient"):
            predictions = walk_forward(frame, features, target, model_name)
            predictions_by_model[model_name] = predictions
            variants[model_name] = metrics(predictions, target)
        # Logistic is the pre-declared production candidate.  The nonlinear
        # model is retained only as an audit comparator; selecting whichever
        # wins on these eight test cycles would leak the test set into model
        # choice and overstate the historical success rate.
        selected = "logistic"
        results[name] = variants
        selected_models[name] = selected
        forecasts[name] = deploy_forecast(frame, features, target, selected)
    payload = {
        "status": "complete",
        "as_of": frame["trade_date"].max().date().isoformat(),
        "history": {
            "first": frame["trade_date"].min().date().isoformat(),
            "last": frame["trade_date"].max().date().isoformat(),
            "days": int(frame["trade_date"].nunique()),
            "sectors": int(frame["sector_code"].nunique()),
        },
        "target_definitions": {
            "rotation_top10": "eligible sector and future 7d effective amount/ratio/breadth/liquidity rank <=10",
            "emerging_top10": "current effective rank >10 and future 7d effective rank <=10",
            "bullish_rotation": "future effective rank <=10 and future return >0 and > cross-sector median",
        },
        "eligibility": {
            "min_members": MIN_MEMBERS,
            "min_coverage": MIN_COVERAGE,
            "min_turnover_percentile": MIN_TURNOVER_PERCENTILE,
            "max_top1_concentration": MAX_TOP1_CONCENTRATION,
            "max_top3_concentration": MAX_TOP3_CONCENTRATION,
            "future_min_breadth": MIN_BREADTH,
        },
        "backtest": results,
        "selected_models": selected_models,
        "forecast": forecasts,
        "production_connected": False,
        "core_modified": False,
    }
    if write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        REPORT.write_text(render(payload), encoding="utf-8")
    return payload


def render(payload: dict) -> str:
    lines = [
        "# 细粒度板块轮动预测V2（研究版）", "",
        f"- 数据截至：{payload['as_of']}",
        f"- 合格板块门槛：至少{payload['eligibility']['min_members']}只成分股，"
        f"覆盖率≥{payload['eligibility']['min_coverage']:.0%}，"
        f"成交容量位于全行业前{1-payload['eligibility']['min_turnover_percentile']:.0%}",
        "- 有效轮动综合资金净额、资金比例、上涨广度和成交容量，并限制资金集中度。",
        "",
    ]
    for target, variants in payload["backtest"].items():
        selected = payload["selected_models"][target]
        value = variants[selected]
        lines += [
            f"## {target}", "",
            f"- 预设模型：{selected}",
            f"- AUC：{value['auc']:.3f}；Brier：{value['brier']:.3f}（基准 {value['baseline_brier']:.3f}）",
            f"- 独立周期Top1：{value['independent_cycle_any_target']['top1']['rate']:.1%}",
            f"- 独立周期Top3：{value['independent_cycle_any_target']['top3']['rate']:.1%}",
            f"- 独立周期Top5：{value['independent_cycle_any_target']['top5']['rate']:.1%}",
            "",
        ]
    lines += [
        "## 使用边界", "",
        "- V2尚未接入生产、推送、V5.2、V6.2或珍宝岛。",
        "- 半年严格样本外独立周期仅8个，必须报告置信区间。",
        "- 板块命中不等于个股命中，必须通过独立个股层复核。",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    payload = run(write=True)
    compact = {
        "status": payload["status"], "as_of": payload["as_of"],
        "selected_models": payload["selected_models"],
        "backtest": payload["backtest"], "forecast": payload["forecast"],
    }
    print(json.dumps(compact, ensure_ascii=False, indent=2))
