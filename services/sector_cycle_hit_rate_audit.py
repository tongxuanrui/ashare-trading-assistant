# -*- coding: utf-8 -*-
"""Non-overlapping 7-session cycle hit-rate audit."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from services.sector_cycle_forecast import ROOT, load_rows, prepare_frame
from services.sector_cycle_forecast_audit import (
    attach_custom_target,
    feature_sets,
    walk_forward,
)


OUTPUT = ROOT / "data" / "strategy_replay" / "sector_cycle_hit_rate_audit.json"
REPORT = OUTPUT.with_suffix(".md")


def attach_realized_rotation(frame: pd.DataFrame, horizon: int = 7) -> pd.DataFrame:
    output = frame.copy()
    grouped = output.groupby("sector_code", group_keys=False)
    amounts = pd.concat(
        [grouped["big_net_amount"].shift(-step) for step in range(1, horizon + 1)], axis=1
    )
    turnover = pd.concat(
        [grouped["total_turnover"].shift(-step) for step in range(1, horizon + 1)], axis=1
    )
    breadth = pd.concat(
        [grouped["positive_member_ratio"].shift(-step) for step in range(1, horizon + 1)], axis=1
    )
    complete = (
        amounts.notna().sum(axis=1).eq(horizon)
        & turnover.notna().sum(axis=1).eq(horizon)
        & breadth.notna().sum(axis=1).eq(horizon)
    )
    output["realized_big_ratio_7d"] = (
        amounts.sum(axis=1) / turnover.sum(axis=1).replace(0, np.nan)
    ).where(complete)
    output["realized_breadth_7d"] = breadth.mean(axis=1).where(complete)
    output["realized_rank_7d"] = output.groupby("trade_date")["realized_big_ratio_7d"].rank(
        method="min", ascending=False
    )
    return output


def non_overlapping_dates(predictions: pd.DataFrame, calendar: list[pd.Timestamp],
                          horizon: int = 7) -> list[pd.Timestamp]:
    available = set(predictions["trade_date"])
    chosen = []
    index = 0
    while index < len(calendar):
        day = calendar[index]
        if day in available:
            chosen.append(day)
            index += horizon
        else:
            index += 1
    return chosen


def evaluate(predictions: pd.DataFrame, realized: pd.DataFrame,
             cycle_dates: list[pd.Timestamp]) -> dict:
    merged = predictions.merge(
        realized[[
            "trade_date", "sector_code", "target_7d", "realized_big_ratio_7d",
            "realized_breadth_7d", "realized_rank_7d",
        ]], on=["trade_date", "sector_code"], how="inner", suffixes=("", "_realized")
    )
    cycles = []
    for day in cycle_dates:
        values = merged[merged["trade_date"] == day].sort_values("probability", ascending=False)
        if values.empty:
            continue
        actual_top1 = values.nsmallest(1, "realized_rank_7d").iloc[0]
        item = {
            "signal_date": day.date().isoformat(),
            "predicted": [],
            "actual_top1": {
                "sector_code": actual_top1["sector_code"],
                "sector_name": actual_top1["sector_name"],
                "realized_big_ratio_7d": float(actual_top1["realized_big_ratio_7d"]),
            },
        }
        for _, row in values.head(5).iterrows():
            item["predicted"].append({
                "sector_code": row["sector_code"], "sector_name": row["sector_name"],
                "probability": float(row["probability"]),
                "persistent_inflow": bool(row["target_7d"]),
                "realized_rank": int(row["realized_rank_7d"]),
                "realized_big_ratio_7d": float(row["realized_big_ratio_7d"]),
            })
        cycles.append(item)

    def rate(predicate) -> float | None:
        return sum(bool(predicate(item)) for item in cycles) / len(cycles) if cycles else None

    metrics = {
        "independent_cycles": len(cycles),
        "top1_persistent_inflow_success": rate(
            lambda item: item["predicted"][0]["persistent_inflow"]
        ),
        "top1_realized_top10_success": rate(
            lambda item: item["predicted"][0]["realized_rank"] <= 10
        ),
        "top1_realized_top5_success": rate(
            lambda item: item["predicted"][0]["realized_rank"] <= 5
        ),
        "top3_any_realized_top10_success": rate(
            lambda item: any(row["realized_rank"] <= 10 for row in item["predicted"][:3])
        ),
        "top3_any_realized_top5_success": rate(
            lambda item: any(row["realized_rank"] <= 5 for row in item["predicted"][:3])
        ),
        "top5_contains_actual_top1_success": rate(
            lambda item: any(row["realized_rank"] == 1 for row in item["predicted"][:5])
        ),
        "top3_all_persistent_inflow_success": rate(
            lambda item: all(row["persistent_inflow"] for row in item["predicted"][:3])
        ),
    }
    return {"metrics": metrics, "cycles": cycles}


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0, center - radius), min(1, center + radius)


def run(write: bool = True) -> dict:
    frame, features = prepare_frame(load_rows())
    targeted = attach_custom_target(frame, 7)
    predictions = walk_forward(
        targeted, feature_sets(features, 7)["full"], 7
    )
    realized = attach_realized_rotation(targeted, 7)
    prediction_dates = sorted(predictions["trade_date"].unique())
    cycles = non_overlapping_dates(predictions, prediction_dates, 7)
    result = evaluate(predictions, realized, cycles)
    overlapping = evaluate(predictions, realized, prediction_dates)
    n = result["metrics"]["independent_cycles"]
    confidence = {}
    for key, value in result["metrics"].items():
        if key == "independent_cycles" or value is None:
            continue
        successes = round(value * n)
        low, high = wilson(successes, n)
        confidence[key] = {
            "successes": successes, "total": n,
            "rate": value, "wilson_95_low": low, "wilson_95_high": high,
        }
    payload = {
        "status": "complete",
        "definition": {
            "cycle": "non-overlapping seven trading sessions",
            "prediction": "top 1/3/5 sectors by point-in-time 7d flow probability",
            "actual_rotation_rank": "future seven-session cumulative big-net amount / turnover",
        },
        "period": {
            "history_first": frame["trade_date"].min().date().isoformat(),
            "history_last": frame["trade_date"].max().date().isoformat(),
            "oos_first": predictions["trade_date"].min().date().isoformat(),
            "oos_last": predictions["trade_date"].max().date().isoformat(),
        },
        **result,
        "overlapping_daily_auxiliary": overlapping["metrics"],
        "confidence_intervals": confidence,
        "core_modified": False,
    }
    if write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        REPORT.write_text(render(payload), encoding="utf-8")
    return payload


def render(payload: dict) -> str:
    metrics = payload["metrics"]
    lines = [
        "# 7交易日板块轮动：独立周期命中率", "",
        f"- 独立样本外周期：{metrics['independent_cycles']}",
        f"- 第一名持续流入：{metrics['top1_persistent_inflow_success']:.1%}",
        f"- 第一名进入未来资金前10：{metrics['top1_realized_top10_success']:.1%}",
        f"- 第一名进入未来资金前5：{metrics['top1_realized_top5_success']:.1%}",
        f"- 前三至少一个进入未来资金前10：{metrics['top3_any_realized_top10_success']:.1%}",
        f"- 前三至少一个进入未来资金前5：{metrics['top3_any_realized_top5_success']:.1%}",
        f"- 前五包含未来资金第一名：{metrics['top5_contains_actual_top1_success']:.1%}",
        "", "## 样本限制", "",
        "- 半年只有约17个自然7交易日周期；前半段还必须用于训练，因此严格样本外独立周期更少。",
        "- 重叠的逐日预测不能冒充独立周期数量。",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
