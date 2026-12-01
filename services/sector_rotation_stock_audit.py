# -*- coding: utf-8 -*-
"""Strict point-in-time joint audit for sector rotation and stock selection.

Research-only.  It reads the V2 sector model and historical PG/CH daily stock
features, and does not modify V5.2, V6.2, ZB, watchlists, subscriptions or any
production table.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from core.l2_pg import fetchall_dict
from services.sector_cycle_forecast import ROOT
from services.sector_rotation_forecast_v2 import (
    HORIZON,
    fit_model,
    prepare_dataset,
    walk_forward,
)


OUTPUT = ROOT / "data" / "strategy_replay" / "sector_rotation_stock_audit.json"
REPORT = OUTPUT.with_suffix(".md")
STOCK_HORIZON = 5
STOCK_FEATURES = [
    "big_net_log", "turnover_log", "big_ratio_5d", "positive_days_5d",
    "buy_ratio_5d", "return_5d", "pma20", "pct_chg",
    "market_amount_pct", "market_ratio_pct", "sector_amount_pct",
    "sector_ratio_pct", "sector_buy_pct", "sector_return_pct",
]


def _main_board(code: str) -> bool:
    return str(code).startswith(("000", "001", "002", "003", "600", "601", "603", "605"))


def load_stock_rows() -> pd.DataFrame:
    rows = fetchall_dict(
        """SELECT f.trade_date,f.code,f.stock_name,m.sector_code,m.sector_name,
                  f.total_turnover,f.big_net_300k,f.big_net_ratio,
                  f.buy_amount_ratio,f.pct_chg,f.completeness_status
           FROM stock_l2_daily_features_current f
           JOIN sector_stock_membership_daily m
             ON m.trade_date=f.trade_date AND m.stock_code=f.code
            AND m.sector_type='tushare_industry'
           WHERE f.source_type='ClickHouse' AND f.completeness_status='COMPLETE'
           ORDER BY f.code,f.trade_date"""
    )
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise RuntimeError("stock_l2_daily_features history is empty")
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    for column in (
        "total_turnover", "big_net_300k", "big_net_ratio",
        "buy_amount_ratio", "pct_chg",
    ):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["return_1d"] = frame["pct_chg"] / 100.0
    frame["main_board"] = frame["code"].map(_main_board)
    return frame.sort_values(["code", "trade_date"]).reset_index(drop=True)


def add_stock_features(frame: pd.DataFrame) -> pd.DataFrame:
    output = frame.copy()
    grouped = output.groupby("code", sort=False)
    output["data_days_5d"] = grouped["big_net_300k"].transform(
        lambda values: values.rolling(5, min_periods=5).count()
    )
    output["big_net_5d"] = grouped["big_net_300k"].transform(
        lambda values: values.rolling(5, min_periods=5).sum()
    )
    output["turnover_5d"] = grouped["total_turnover"].transform(
        lambda values: values.rolling(5, min_periods=5).sum()
    )
    output["positive_days_5d"] = grouped["big_net_300k"].transform(
        lambda values: values.gt(0).rolling(5, min_periods=5).sum()
    )
    output["buy_ratio_5d"] = grouped["buy_amount_ratio"].transform(
        lambda values: values.rolling(5, min_periods=5).mean()
    )
    output["big_ratio_5d"] = output["big_net_5d"] / output["turnover_5d"].replace(0, np.nan)
    log_return = np.log1p(output["return_1d"].clip(lower=-.99))
    output["return_5d"] = np.expm1(
        log_return.groupby(output["code"]).transform(
            lambda values: values.rolling(5, min_periods=5).sum()
        )
    )
    output["price_index"] = (1 + output["return_1d"].fillna(0)).groupby(output["code"]).cumprod()
    output["ma20_index"] = output.groupby("code")["price_index"].transform(
        lambda values: values.rolling(20, min_periods=15).mean()
    )
    output["pma20"] = (output["price_index"] / output["ma20_index"] - 1) * 100

    future = pd.concat(
        [grouped["return_1d"].shift(-step) for step in range(1, STOCK_HORIZON + 1)], axis=1
    )
    output["future_return_5d"] = (1 + future).prod(axis=1, min_count=STOCK_HORIZON) - 1
    future_path = (1 + future).cumprod(axis=1) - 1
    output["future_mfe_close_5d"] = future_path.max(axis=1).where(future.notna().all(axis=1))
    output["future_mae_close_5d"] = future_path.min(axis=1).where(future.notna().all(axis=1))
    output["sector_future_median_5d"] = output.groupby(
        ["trade_date", "sector_code"]
    )["future_return_5d"].transform("median")

    output["stock_base_eligible"] = (
        output["main_board"]
        & ~output["stock_name"].fillna("").str.upper().str.contains("ST")
        & output["data_days_5d"].eq(5)
        & (output["turnover_5d"] >= 150_000_000)
        & output["pma20"].between(-5, 5)
        & (output["pct_chg"] <= 5)
    )
    output["flow_confirmed"] = (
        (output["big_net_5d"] > 0)
        & (output["positive_days_5d"] >= 3)
        & (output["buy_ratio_5d"] >= .50)
        & (output["big_net_300k"] > 0)
    )

    eligible = output[output["stock_base_eligible"]].copy()
    eligible["big_net_log"] = np.sign(eligible["big_net_5d"]) * np.log1p(eligible["big_net_5d"].abs())
    eligible["turnover_log"] = np.log1p(eligible["turnover_5d"].clip(lower=0))
    for keys, source, target in (
        (["trade_date"], "big_net_5d", "market_amount_pct"),
        (["trade_date"], "big_ratio_5d", "market_ratio_pct"),
        (["trade_date", "sector_code"], "big_net_5d", "sector_amount_pct"),
        (["trade_date", "sector_code"], "big_ratio_5d", "sector_ratio_pct"),
        (["trade_date", "sector_code"], "buy_ratio_5d", "sector_buy_pct"),
        (["trade_date", "sector_code"], "return_5d", "sector_return_pct"),
    ):
        eligible[target] = eligible.groupby(keys)[source].rank(pct=True)
    eligible["target_stock_outperform"] = (
        (eligible["future_return_5d"] > 0)
        & (eligible["future_return_5d"] > eligible["sector_future_median_5d"])
    )
    eligible["target_stock_opportunity"] = (
        (eligible["future_return_5d"] > 0)
        & (eligible["future_mfe_close_5d"] >= .03)
        & (eligible["future_mae_close_5d"] > -.05)
    )
    return eligible


def stock_walk_forward(stock: pd.DataFrame, prediction_dates: list[pd.Timestamp]) -> pd.DataFrame:
    labelled = stock[stock["future_return_5d"].notna()].copy()
    all_dates = sorted(stock["trade_date"].unique())
    outputs = []
    for month in sorted({pd.Timestamp(day).to_period("M") for day in prediction_dates}):
        block_dates = [day for day in prediction_dates if pd.Timestamp(day).to_period("M") == month]
        first = block_dates[0]
        mature_cut = all_dates[all_dates.index(first) - STOCK_HORIZON]
        train = labelled[labelled["trade_date"] <= mature_cut]
        train_dates = sorted(train["trade_date"].unique())
        split = train_dates[max(20, int(len(train_dates) * .80)) - 1]
        development = train[train["trade_date"] <= split]
        validation = train[train["trade_date"] > split]

        def build_model():
            return Pipeline([
                ("impute", SimpleImputer(strategy="median", add_indicator=True)),
                ("scale", StandardScaler()),
                ("model", Ridge(alpha=20.0)),
            ])

        calibrator = build_model()
        calibrator.fit(
            development[STOCK_FEATURES],
            development["future_return_5d"].clip(lower=-.15, upper=.15),
        )
        validation_prediction = calibrator.predict(validation[STOCK_FEATURES])
        entry_threshold = float(np.quantile(validation_prediction, .95))
        validation_selected = validation[validation_prediction >= entry_threshold]
        validation_mean = float(validation_selected["future_return_5d"].mean())
        validation_win = float((validation_selected["future_return_5d"] > 0).mean())
        validation_passed = bool(
            len(validation_selected) >= 50
            and validation_mean >= .01
            and validation_win >= .55
        )

        model = build_model()
        model.fit(train[STOCK_FEATURES], train["future_return_5d"].clip(lower=-.15, upper=.15))
        block = stock[stock["trade_date"].isin(block_dates)].copy()
        block["stock_expected_return"] = model.predict(block[STOCK_FEATURES])
        block["entry_threshold"] = entry_threshold
        block["validation_mean_return"] = validation_mean
        block["validation_win_rate"] = validation_win
        block["entry_allowed"] = validation_passed & (
            block["stock_expected_return"] >= entry_threshold
        )
        outputs.append(block)
    return pd.concat(outputs, ignore_index=True)


def stock_model_metrics(predictions: pd.DataFrame) -> dict:
    valid = predictions[
        predictions["future_return_5d"].notna()
        & predictions["stock_expected_return"].notna()
    ].copy()
    valid["prediction_percentile"] = valid.groupby("trade_date")[
        "stock_expected_return"
    ].rank(pct=True)
    top5 = valid[valid["prediction_percentile"] >= .95]
    top10 = valid[valid["prediction_percentile"] >= .90]
    allowed = valid[valid["entry_allowed"]]
    monthly = []
    for month, rows in valid.groupby(valid["trade_date"].dt.to_period("M")):
        selected = rows[rows["prediction_percentile"] >= .95]
        monthly.append({
            "month": str(month), "samples": int(len(rows)),
            "base_mean_return": float(rows["future_return_5d"].mean()),
            "top5pct_mean_return": float(selected["future_return_5d"].mean()),
            "top5pct_positive_rate": float((selected["future_return_5d"] > 0).mean()),
        })
    return {
        "samples": int(len(valid)),
        "spearman": float(valid["stock_expected_return"].corr(valid["future_return_5d"], method="spearman")),
        "base_mean_return": float(valid["future_return_5d"].mean()),
        "top10pct_mean_return": float(top10["future_return_5d"].mean()),
        "top5pct_mean_return": float(top5["future_return_5d"].mean()),
        "top5pct_positive_rate": float((top5["future_return_5d"] > 0).mean()),
        "entry_allowed_samples": int(len(allowed)),
        "entry_allowed_mean_return": float(allowed["future_return_5d"].mean()) if len(allowed) else None,
        "monthly": monthly,
    }


def audit_variant(sector_frame: pd.DataFrame, common_features: list[str],
                  stock_predictions: pd.DataFrame, name: str,
                  require_flow_confirmation: bool,
                  hard_sector_filter: bool = True) -> dict:
    target = f"target_{name}"
    features = common_features + [f"prior_{name}"]
    sector_predictions = walk_forward(sector_frame, features, target, "logistic")
    dates = sorted(sector_predictions["trade_date"].unique())[::HORIZON]
    cycle_results = []
    for day in dates:
        sectors = sector_predictions[sector_predictions["trade_date"] == day]
        if name == "emerging_top10":
            sectors = sectors[sectors["current_effective_rank"] > 10]
        sectors = sectors.nlargest(3, "probability")
        sector_codes = set(sectors["sector_code"])
        day_sectors = sector_predictions[sector_predictions["trade_date"] == day].copy()
        day_sectors["sector_probability_pct"] = day_sectors["probability"].rank(pct=True)
        candidates = stock_predictions[stock_predictions["trade_date"] == day].merge(
            day_sectors[["sector_code", "probability", "sector_probability_pct"]],
            on="sector_code", how="inner",
        )
        if hard_sector_filter:
            candidates = candidates[candidates["sector_code"].isin(sector_codes)]
        if require_flow_confirmation:
            candidates = candidates[candidates["flow_confirmed"]]
        candidates["combined_expected_return"] = (
            candidates["stock_expected_return"]
            + .01 * (candidates["sector_probability_pct"] - .50)
        )
        # The threshold is frozen from the preceding validation window. If
        # that window lacked positive net expectancy, this month stays flat.
        candidates = candidates[candidates["entry_allowed"]].nlargest(
            5, "combined_expected_return"
        )
        cycle_results.append({
            "trade_date": pd.Timestamp(day).date().isoformat(),
            "predicted_sectors": sectors[["sector_code", "sector_name", "probability"]].to_dict("records"),
            "candidate_count": int(len(candidates)),
            "candidates": candidates[[
                "code", "stock_name", "sector_name", "stock_expected_return",
                "combined_expected_return", "entry_threshold",
                "validation_mean_return", "validation_win_rate", "pma20",
                "big_net_5d", "big_ratio_5d", "positive_days_5d",
                "future_return_5d", "future_mfe_close_5d", "future_mae_close_5d",
                "sector_future_median_5d", "target_stock_opportunity",
            ]].to_dict("records"),
            "any_stock_success": bool(candidates["target_stock_opportunity"].any()) if len(candidates) else False,
            "top1_stock_success": bool(candidates.head(1)["target_stock_opportunity"].any()) if len(candidates) else False,
        })
    nonempty = [row for row in cycle_results if row["candidate_count"]]
    all_returns = [
        item["future_return_5d"] for row in cycle_results for item in row["candidates"]
        if item["future_return_5d"] is not None
    ]
    return {
        "sector_target": name,
        "flow_confirmation_required": require_flow_confirmation,
        "hard_sector_filter": hard_sector_filter,
        "cycles": len(cycle_results),
        "cycles_with_candidates": len(nonempty),
        "top1_stock_success_rate": float(np.mean([row["top1_stock_success"] for row in cycle_results])),
        "top5_any_stock_success_rate": float(np.mean([row["any_stock_success"] for row in cycle_results])),
        "candidate_average_future_5d_return": float(np.mean(all_returns)) if all_returns else None,
        "cycle_results": cycle_results,
    }


def joint_backtest() -> dict:
    sector_frame, common_features = prepare_dataset()
    stock = add_stock_features(load_stock_rows())
    sector_dates = sorted(
        walk_forward(
            sector_frame,
            common_features + ["prior_bullish_rotation"],
            "target_bullish_rotation",
            "logistic",
        )["trade_date"].unique()
    )
    stock_predictions = stock_walk_forward(stock, sector_dates)
    variants = {
        f"{name}_{'flow' if flow else 'ml'}": audit_variant(
            sector_frame, common_features, stock_predictions, name, flow
        )
        for name in ("emerging_top10", "bullish_rotation")
        for flow in (False, True)
    }
    variants["bullish_rotation_soft_overlay"] = audit_variant(
        sector_frame, common_features, stock_predictions,
        "bullish_rotation", False, hard_sector_filter=False,
    )
    variants["bullish_rotation_soft_overlay_flow"] = audit_variant(
        sector_frame, common_features, stock_predictions,
        "bullish_rotation", True, hard_sector_filter=False,
    )
    result = {
        "status": "complete",
        "definition": {
            "sector": "top3 predicted emerging effective rotation sectors",
            "stock": "main-board, own 5d flow persistent, not overheated, future 5d positive and beats sector median",
        },
        "variants": variants,
        "stock_model_metrics": stock_model_metrics(stock_predictions),
        "production_connected": False,
        "core_modified": False,
    }
    return result


def render(payload: dict) -> str:
    lines = [
        "# 板块轮动＋个股联合回测",
        "",
    ]
    for name, value in payload["variants"].items():
        average = value["candidate_average_future_5d_return"]
        average_text = f"{average:.2%}" if average is not None else "—（无候选）"
        lines += [
            f"## {name}", "",
            f"- 独立周期：{value['cycles']}",
            f"- 有合格个股的周期：{value['cycles_with_candidates']}",
            f"- Top1个股成功率：{value['top1_stock_success_rate']:.1%}",
            f"- 每周期Top5至少一只成功：{value['top5_any_stock_success_rate']:.1%}",
            f"- 候选未来5日平均收益：{average_text}", "",
        ]
    lines += [
        "板块命中不等于个股命中；仅统计股票自身条件通过后的结果。",
        "研究结果未接入生产。",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    result = joint_backtest()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    REPORT.write_text(render(result), encoding="utf-8")
    compact = {
        name: {key: value for key, value in variant.items() if key != "cycle_results"}
        for name, variant in result["variants"].items()
    }
    print(json.dumps(compact, ensure_ascii=False, indent=2))
