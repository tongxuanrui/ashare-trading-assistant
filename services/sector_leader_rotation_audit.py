# -*- coding: utf-8 -*-
"""Point-in-time audit of sector leader/mid-cap rotation patterns.

Research only. Daily stock features are derived from the remote ClickHouse
transaction tables and stored in PostgreSQL for bounded replay. A small latest
day sample is cross-checked against raw ClickHouse through ch_query_gateway.
The module never imports or modifies V5.2/V6.2 or the formal AB scanner.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys
from typing import Mapping

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.ch_query_gateway import fetch_transaction_flow
from core.l2_pg import fetchall_dict


OUTPUT = ROOT / "data" / "strategy_replay" / "sector_leader_rotation_audit.json"
REPORT = OUTPUT.with_suffix(".md")
MAINBOARD_PREFIXES = ("000", "001", "002", "003", "600", "601", "603", "605")
PRIMARY_LIQUIDITY_FLOOR = 100_000_000.0
HORIZON = 5


def is_mainboard(code: object) -> bool:
    return str(code or "")[:3] in MAINBOARD_PREFIXES


def load_ch_derived_rows() -> pd.DataFrame:
    rows = fetchall_dict(
        """SELECT f.trade_date,f.code,f.stock_name,m.sector_code,m.sector_name,
                  f.total_turnover,f.big_net_300k,f.big_net_ratio,
                  f.buy_amount_ratio,f.pct_chg,f.completeness_status
           FROM stock_l2_daily_features_current f
           JOIN sector_stock_membership_daily m
             ON m.trade_date=f.trade_date AND m.stock_code=f.code
            AND m.sector_type='tushare_industry'
           WHERE f.source_type='ClickHouse'
             AND f.completeness_status='COMPLETE'
           ORDER BY f.code,f.trade_date"""
    )
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise RuntimeError("ClickHouse-derived stock daily feature history is empty")
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    for column in (
        "total_turnover", "big_net_300k", "big_net_ratio",
        "buy_amount_ratio", "pct_chg",
    ):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["mainboard"] = frame["code"].map(is_mainboard)
    frame["non_st"] = ~frame["stock_name"].fillna("").str.upper().str.contains("ST")
    frame["return_1d"] = frame["pct_chg"] / 100.0
    return frame.sort_values(["code", "trade_date"]).reset_index(drop=True)


def add_point_in_time_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Calculate shared rolling features once for all role sensitivities."""
    output = frame[frame["mainboard"] & frame["non_st"]].copy()
    grouped = output.groupby("code", sort=False)
    output["history_days_20"] = grouped["total_turnover"].transform(
        lambda values: values.rolling(20, min_periods=1).count()
    )
    output["turnover_median_20"] = grouped["total_turnover"].transform(
        lambda values: values.rolling(20, min_periods=15).median()
    )
    output["turnover_5d"] = grouped["total_turnover"].transform(
        lambda values: values.rolling(5, min_periods=5).sum()
    )
    output["big_net_5d"] = grouped["big_net_300k"].transform(
        lambda values: values.rolling(5, min_periods=5).sum()
    )
    output["positive_days_5d"] = grouped["big_net_300k"].transform(
        lambda values: values.gt(0).rolling(5, min_periods=5).sum()
    )
    output["buy_ratio_5d"] = grouped["buy_amount_ratio"].transform(
        lambda values: values.rolling(5, min_periods=5).mean()
    )
    output["big_ratio_5d"] = (
        output["big_net_5d"] / output["turnover_5d"].replace(0, np.nan)
    )
    log_return = np.log1p(output["return_1d"].clip(lower=-.99))
    output["return_5d"] = np.expm1(
        log_return.groupby(output["code"]).transform(
            lambda values: values.rolling(5, min_periods=5).sum()
        )
    )
    output["volatility_20"] = grouped["return_1d"].transform(
        lambda values: values.rolling(20, min_periods=15).std()
    )
    output["extreme_days_20"] = grouped["pct_chg"].transform(
        lambda values: values.abs().ge(9.5).rolling(20, min_periods=15).sum()
    )
    for horizon in (1, 3, 5, 7):
        future = pd.concat(
            [grouped["return_1d"].shift(-step) for step in range(1, horizon + 1)],
            axis=1,
        )
        output[f"future_return_{horizon}d"] = (
            (1 + future).prod(axis=1, min_count=horizon) - 1
        )
    return output


def add_point_in_time_roles(
    frame: pd.DataFrame,
    *,
    liquidity_floor: float = PRIMARY_LIQUIDITY_FLOOR,
    leader_count: int = 2,
    mid_count: int = 3,
) -> pd.DataFrame:
    """Assign dynamic leader/mid roles using information available at D close."""
    output = (
        frame.copy() if "turnover_median_20" in frame.columns
        else add_point_in_time_features(frame)
    )

    output["core_eligible"] = (
        output["mainboard"]
        & output["non_st"]
        & output["history_days_20"].ge(15)
        & output["turnover_median_20"].ge(float(liquidity_floor))
        & output["extreme_days_20"].le(2)
        & output[["big_ratio_5d", "buy_ratio_5d", "return_5d"]].notna().all(axis=1)
    )
    eligible = output[output["core_eligible"]].copy()
    keys = ["trade_date", "sector_code"]
    eligible["core_member_count"] = eligible.groupby(keys)["code"].transform("count")
    eligible = eligible[eligible["core_member_count"] >= leader_count + mid_count]
    eligible["capacity_pct"] = eligible.groupby(keys)["turnover_median_20"].rank(pct=True)
    eligible["flow_pct"] = eligible.groupby(keys)["big_ratio_5d"].rank(pct=True)
    eligible["return_pct"] = eligible.groupby(keys)["return_5d"].rank(pct=True)
    eligible["buy_pct"] = eligible.groupby(keys)["buy_ratio_5d"].rank(pct=True)
    eligible["leadership_score"] = (
        .45 * eligible["capacity_pct"]
        + .25 * eligible["flow_pct"]
        + .20 * eligible["return_pct"]
        + .10 * eligible["buy_pct"]
    )
    eligible["leadership_rank"] = eligible.groupby(keys)["leadership_score"].rank(
        ascending=False, method="first"
    )
    eligible["capacity_rank"] = eligible.groupby(keys)["turnover_median_20"].rank(
        ascending=False, method="first"
    )
    eligible["role"] = "other_core"
    eligible.loc[eligible["leadership_rank"] <= leader_count, "role"] = "leader"
    eligible["midline_capacity_rank"] = np.nan
    remaining = eligible["role"].eq("other_core")
    eligible.loc[remaining, "midline_capacity_rank"] = (
        eligible.loc[remaining]
        .groupby(keys)["turnover_median_20"]
        .rank(ascending=False, method="first")
    )
    mid_mask = (
        eligible["role"].eq("other_core")
        & eligible["midline_capacity_rank"].le(mid_count)
    )
    eligible.loc[mid_mask, "role"] = "midline"
    return eligible.sort_values(["trade_date", "sector_code", "leadership_rank"])


def _weighted_mean(values: pd.Series, weights: pd.Series) -> float:
    valid = values.notna() & weights.notna() & weights.gt(0)
    if not valid.any():
        return float("nan")
    return float(np.average(values[valid], weights=weights[valid]))


def aggregate_sector_role_days(roles: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (day, sector_code), block in roles.groupby(["trade_date", "sector_code"], sort=True):
        leaders = block[block["role"] == "leader"]
        midline = block[block["role"] == "midline"]
        if leaders.empty or midline.empty:
            continue

        def sums(values: pd.DataFrame) -> tuple[float, float, float]:
            turnover = float(values["turnover_5d"].sum())
            net = float(values["big_net_5d"].sum())
            return net, turnover, net / turnover if turnover else float("nan")

        leader_net, leader_turnover, leader_ratio = sums(leaders)
        mid_net, mid_turnover, mid_ratio = sums(midline)
        rows.append({
            "trade_date": day,
            "sector_code": sector_code,
            "sector_name": str(block["sector_name"].iloc[0]),
            "core_member_count": int(len(block)),
            "leader_codes": leaders["code"].tolist(),
            "leader_names": leaders["stock_name"].tolist(),
            "midline_codes": midline["code"].tolist(),
            "midline_names": midline["stock_name"].tolist(),
            "leader_big_ratio_5d": leader_ratio,
            "midline_big_ratio_5d": mid_ratio,
            "leader_big_net_5d": leader_net,
            "midline_big_net_5d": mid_net,
            "leader_today_big_net": float(leaders["big_net_300k"].sum()),
            "midline_today_big_net": float(midline["big_net_300k"].sum()),
            "leader_positive_days_5d": float(leaders["positive_days_5d"].mean()),
            "midline_positive_days_5d": float(midline["positive_days_5d"].mean()),
            "leader_return_5d": _weighted_mean(leaders["return_5d"], leaders["turnover_median_20"]),
            "midline_return_5d": _weighted_mean(midline["return_5d"], midline["turnover_median_20"]),
            "sector_return_5d": _weighted_mean(block["return_5d"], block["turnover_median_20"]),
            "future_leader_return_3d": _weighted_mean(leaders["future_return_3d"], leaders["turnover_median_20"]),
            "future_leader_return_5d": _weighted_mean(leaders["future_return_5d"], leaders["turnover_median_20"]),
            "future_midline_return_3d": _weighted_mean(midline["future_return_3d"], midline["turnover_median_20"]),
            "future_midline_return_5d": _weighted_mean(midline["future_return_5d"], midline["turnover_median_20"]),
            "future_sector_return_3d": _weighted_mean(block["future_return_3d"], block["turnover_median_20"]),
            "future_sector_return_5d": _weighted_mean(block["future_return_5d"], block["turnover_median_20"]),
            "future_sector_return_7d": _weighted_mean(block["future_return_7d"], block["turnover_median_20"]),
        })
    sectors = pd.DataFrame(rows).sort_values(["sector_code", "trade_date"])
    if sectors.empty:
        raise RuntimeError("no eligible leader/midline sector-day rows")
    group = sectors.groupby("sector_code", sort=False)
    sectors["leader_ratio_prior3"] = group["leader_big_ratio_5d"].transform(
        lambda values: values.shift(1).rolling(3, min_periods=2).mean()
    )
    sectors["leader_flow_acceleration"] = (
        sectors["leader_big_ratio_5d"] - sectors["leader_ratio_prior3"]
    )
    sectors["midline_ratio_prior3"] = group["midline_big_ratio_5d"].transform(
        lambda values: values.shift(1).rolling(3, min_periods=2).mean()
    )
    sectors["midline_flow_acceleration"] = (
        sectors["midline_big_ratio_5d"] - sectors["midline_ratio_prior3"]
    )
    sectors["leader_flow_rank"] = sectors.groupby("trade_date")[
        "leader_big_ratio_5d"
    ].rank(ascending=False, method="min")
    sectors["leader_flow_rank_pct"] = sectors.groupby("trade_date")[
        "leader_big_ratio_5d"
    ].rank(pct=True)
    prior_rank = group["leader_flow_rank"].shift(3)
    sectors["leader_rank_improvement_3d"] = prior_rank - sectors["leader_flow_rank"]
    sectors["leader_midline_gap"] = (
        sectors["leader_big_ratio_5d"] - sectors["midline_big_ratio_5d"]
    )
    sectors["leader_ignition"] = (
        sectors["leader_big_ratio_5d"].gt(0)
        & sectors["leader_today_big_net"].gt(0)
        & sectors["leader_positive_days_5d"].ge(3)
        & sectors["leader_return_5d"].between(-.05, .08)
        & sectors["leader_flow_acceleration"].gt(0)
        & sectors["leader_flow_rank_pct"].ge(.65)
    )
    sectors["leader_to_midline_gap"] = (
        sectors["leader_ignition"]
        & sectors["midline_big_ratio_5d"].le(0)
        & sectors["midline_return_5d"].le(.03)
    )
    sectors["leader_midline_sync"] = (
        sectors["leader_ignition"]
        & sectors["midline_big_ratio_5d"].gt(0)
        & sectors["midline_positive_days_5d"].ge(2)
    )
    sectors["rank_acceleration"] = (
        sectors["leader_ignition"]
        & sectors["leader_rank_improvement_3d"].ge(5)
    )
    sectors["leader_without_breadth"] = (
        sectors["leader_ignition"]
        & sectors["midline_big_ratio_5d"].lt(0)
        & sectors["midline_today_big_net"].lt(0)
    )
    sectors["leader_underreaction"] = (
        sectors["leader_big_ratio_5d"].gt(0)
        & sectors["leader_today_big_net"].gt(0)
        & sectors["leader_positive_days_5d"].ge(3)
        & sectors["leader_return_5d"].between(-.05, .02)
        & sectors["sector_return_5d"].le(.03)
    )
    sectors["midline_early_accumulation"] = (
        sectors["midline_big_ratio_5d"].gt(0)
        & sectors["midline_today_big_net"].gt(0)
        & sectors["midline_positive_days_5d"].ge(3)
        & sectors["midline_flow_acceleration"].gt(0)
        & sectors["midline_return_5d"].between(-.05, .03)
        & sectors["sector_return_5d"].le(.03)
    )
    sectors["leader_to_midline_handoff"] = (
        sectors["leader_big_ratio_5d"].gt(0)
        & sectors["midline_big_ratio_5d"].gt(0)
        & sectors["leader_flow_acceleration"].le(0)
        & sectors["midline_flow_acceleration"].gt(0)
        & sectors["midline_return_5d"].le(sectors["leader_return_5d"])
        & sectors["midline_return_5d"].le(.05)
    )
    for horizon in (3, 5, 7):
        median = sectors.groupby("trade_date")[f"future_sector_return_{horizon}d"].transform("median")
        sectors[f"future_sector_relative_{horizon}d"] = (
            sectors[f"future_sector_return_{horizon}d"] - median
        )
    return sectors.sort_values(["trade_date", "sector_code"]).reset_index(drop=True)


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, center - radius), min(1.0, center + radius)


def first_in_cluster(rows: pd.DataFrame, signal: str, gap: int = HORIZON) -> pd.DataFrame:
    """Keep the first event per sector in each gap-session signal cluster."""
    selected = rows[rows[signal] & rows["future_sector_return_5d"].notna()].copy()
    kept = []
    all_dates = sorted(rows["trade_date"].unique())
    positions = {day: index for index, day in enumerate(all_dates)}
    for _, block in selected.groupby("sector_code"):
        last = -10_000
        for index in block.sort_values("trade_date").index:
            position = positions[rows.loc[index, "trade_date"]]
            if position - last >= gap:
                kept.append(index)
                last = position
    return rows.loc[kept].sort_values(["trade_date", "sector_code"])


def event_metrics(rows: pd.DataFrame, signal: str) -> dict:
    events = first_in_cluster(rows, signal)
    baseline = rows[rows["future_sector_return_5d"].notna()]
    split_date = sorted(rows["trade_date"].unique())[int(rows["trade_date"].nunique() * .70)]

    def one(values: pd.DataFrame, base: pd.DataFrame) -> dict:
        n = len(values)
        sector_wins = int(values["future_sector_return_5d"].gt(0).sum())
        mid_wins = int(values["future_midline_return_5d"].gt(0).sum())
        relative_wins = int(values["future_sector_relative_5d"].gt(0).sum())
        sector_rate = sector_wins / n if n else None
        base_rate = float(base["future_sector_return_5d"].gt(0).mean()) if len(base) else None
        low, high = wilson(sector_wins, n)
        return {
            "events": int(n),
            "positive_events": int(sector_wins),
            "baseline_events": int(len(base)),
            "baseline_positive_events": int(base["future_sector_return_5d"].gt(0).sum()),
            "sector_3d_mean": float(values["future_sector_return_3d"].mean()) if n else None,
            "sector_5d_mean": float(values["future_sector_return_5d"].mean()) if n else None,
            "sector_7d_mean": float(values["future_sector_return_7d"].mean()) if n else None,
            "sector_5d_positive_rate": sector_rate,
            "sector_5d_positive_wilson95": [low, high] if n else None,
            "baseline_sector_5d_positive_rate": base_rate,
            "positive_rate_lift": sector_rate - base_rate if n and base_rate is not None else None,
            "sector_relative_3d_mean": float(values["future_sector_relative_3d"].mean()) if n else None,
            "sector_relative_5d_mean": float(values["future_sector_relative_5d"].mean()) if n else None,
            "sector_relative_7d_mean": float(values["future_sector_relative_7d"].mean()) if n else None,
            "sector_5d_outperform_rate": relative_wins / n if n else None,
            "midline_3d_mean": float(values["future_midline_return_3d"].mean()) if n else None,
            "midline_5d_mean": float(values["future_midline_return_5d"].mean()) if n else None,
            "midline_5d_positive_rate": mid_wins / n if n else None,
            "leader_5d_mean": float(values["future_leader_return_5d"].mean()) if n else None,
        }

    development_events = events[events["trade_date"] < split_date]
    holdout_events = events[events["trade_date"] >= split_date]
    return {
        "definition": signal,
        "full": one(events, baseline),
        "development": one(
            development_events, baseline[baseline["trade_date"] < split_date]
        ),
        "holdout": one(holdout_events, baseline[baseline["trade_date"] >= split_date]),
        "holdout_examples": holdout_events.tail(20)[[
            "trade_date", "sector_name", "leader_names", "midline_names",
            "leader_big_ratio_5d", "midline_big_ratio_5d",
            "future_sector_return_5d", "future_midline_return_5d",
        ]].to_dict("records"),
    }


def role_transition_metrics(roles: pd.DataFrame) -> dict:
    ordered = roles.sort_values(["code", "trade_date"]).copy()
    grouped = ordered.groupby("code", sort=False)
    output = {}
    for horizon in (1, 3, 5):
        future = grouped["role"].shift(-horizon)
        leader = ordered["role"].eq("leader") & future.notna()
        midline = ordered["role"].eq("midline") & future.notna()
        other = ordered["role"].eq("other_core") & future.notna()
        output[f"{horizon}d"] = {
            "leader_samples": int(leader.sum()),
            "leader_remains_leader": float(future[leader].eq("leader").mean()),
            "leader_remains_core": float(future[leader].isin(["leader", "midline"]).mean()),
            "midline_samples": int(midline.sum()),
            "midline_becomes_leader": float(future[midline].eq("leader").mean()),
            "midline_remains_core": float(future[midline].isin(["leader", "midline"]).mean()),
            "other_samples": int(other.sum()),
            "other_becomes_leader": float(future[other].eq("leader").mean()),
            "midline_promotion_lift_vs_other": (
                float(future[midline].eq("leader").mean())
                - float(future[other].eq("leader").mean())
            ),
        }
    return output


def conditional_midline_promotion(roles: pd.DataFrame, sectors: pd.DataFrame) -> dict:
    signal_names = (
        "leader_ignition", "leader_to_midline_gap", "leader_midline_sync",
        "leader_underreaction", "midline_early_accumulation",
        "leader_to_midline_handoff",
    )
    signal_frame = sectors[["trade_date", "sector_code", *signal_names]]
    values = roles.merge(signal_frame, on=["trade_date", "sector_code"], how="left")
    values = values.sort_values(["code", "trade_date"])
    grouped = values.groupby("code", sort=False)
    output = {}
    for horizon in (3, 5):
        future = grouped["role"].shift(-horizon)
        midline = values["role"].eq("midline") & future.notna()
        baseline = float(future[midline].eq("leader").mean())
        output[f"{horizon}d"] = {
            "baseline_midline_becomes_leader": baseline,
            "signals": {},
        }
        for signal in signal_names:
            selected = midline & values[signal].fillna(False)
            rate = float(future[selected].eq("leader").mean()) if selected.any() else None
            output[f"{horizon}d"]["signals"][signal] = {
                "samples": int(selected.sum()),
                "becomes_leader_rate": rate,
                "lift_vs_midline_baseline": rate - baseline if rate is not None else None,
            }
    return output


def persistence_and_recurrence(sectors: pd.DataFrame) -> dict:
    ordered = sectors.sort_values(["sector_code", "trade_date"]).copy()
    grouped = ordered.groupby("sector_code", sort=False)
    persistence = {}
    for lag in range(1, 16):
        prior = grouped["leader_big_ratio_5d"].shift(lag)
        valid = prior.notna() & ordered["leader_big_ratio_5d"].notna()
        persistence[str(lag)] = (
            float(ordered.loc[valid, "leader_big_ratio_5d"].corr(prior[valid], method="spearman"))
            if valid.sum() >= 30 else None
        )
    intervals = []
    calendar = sorted(ordered["trade_date"].unique())
    positions = {day: index for index, day in enumerate(calendar)}
    for _, block in ordered.groupby("sector_code"):
        flags = block.sort_values("trade_date")["leader_ignition"]
        starts = block.loc[flags & ~flags.shift(1, fill_value=False), "trade_date"].tolist()
        intervals.extend(
            positions[right] - positions[left] for left, right in zip(starts, starts[1:])
        )
    interval_array = np.asarray(intervals, dtype=float)
    return {
        "leader_flow_spearman_by_lag": persistence,
        "recurrence_intervals": int(len(intervals)),
        "recurrence_median_sessions": float(np.median(interval_array)) if len(interval_array) else None,
        "recurrence_q25_sessions": float(np.quantile(interval_array, .25)) if len(interval_array) else None,
        "recurrence_q75_sessions": float(np.quantile(interval_array, .75)) if len(interval_array) else None,
        "recurrence_coefficient_of_variation": (
            float(interval_array.std(ddof=1) / interval_array.mean())
            if len(interval_array) > 1 and interval_array.mean() else None
        ),
    }


def raw_ch_crosscheck(roles: pd.DataFrame) -> dict:
    latest = roles["trade_date"].max()
    latest_leaders = roles[
        roles["trade_date"].eq(latest) & roles["role"].eq("leader")
    ].nlargest(20, "turnover_median_20")
    codes = latest_leaders["code"].tolist()
    if not codes:
        return {"passed": False, "reason": "no_latest_leaders"}
    remote = fetch_transaction_flow(codes, [latest.date()], big_amount=300_000)
    comparisons = []
    for _, row in latest_leaders.iterrows():
        day = latest.date().isoformat()
        raw = remote.get(row["code"], {}).get(day)
        if not raw:
            continue
        pg = float(row["big_net_300k"])
        ch = float(raw["big_net_amount"])
        comparisons.append({
            "code": row["code"], "pg_big_net_300k": pg, "raw_ch_big_net_300k": ch,
            "sign_match": (pg == 0 and ch == 0) or (pg > 0) == (ch > 0),
            "relative_difference": abs(pg - ch) / max(abs(pg), abs(ch), 1.0),
        })
    return {
        "passed": len(comparisons) >= max(1, int(len(codes) * .80))
                  and float(np.mean([row["sign_match"] for row in comparisons])) >= .95,
        "trade_date": latest.date().isoformat(),
        "requested": len(codes),
        "matched": len(comparisons),
        "sign_agreement": float(np.mean([row["sign_match"] for row in comparisons])) if comparisons else None,
        "median_relative_difference": float(np.median([row["relative_difference"] for row in comparisons])) if comparisons else None,
        "comparisons": comparisons,
    }


def run(*, raw_crosscheck: bool = True) -> dict:
    base = load_ch_derived_rows()
    point_in_time = add_point_in_time_features(base)
    roles = add_point_in_time_roles(point_in_time)
    sectors = aggregate_sector_role_days(roles)
    trade_dates = sorted(pd.Timestamp(day) for day in sectors["trade_date"].unique())
    split_index = int(len(trade_dates) * .70)
    split_date = trade_dates[split_index]
    signals = [
        "leader_ignition", "leader_to_midline_gap", "leader_midline_sync",
        "rank_acceleration", "leader_without_breadth", "leader_underreaction",
        "midline_early_accumulation", "leader_to_midline_handoff",
    ]
    sensitivity = {}
    for floor in (50_000_000.0, 100_000_000.0, 200_000_000.0):
        role_variant = add_point_in_time_roles(point_in_time, liquidity_floor=floor)
        sector_variant = aggregate_sector_role_days(role_variant)
        sensitivity[str(int(floor))] = {
            signal: event_metrics(sector_variant, signal)["holdout"] for signal in signals
        }
    payload = {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(),
        "status": "complete",
        "research_only": True,
        "production_connected": False,
        "core_modified": False,
        "data_provenance": {
            "transaction_source": "remote ClickHouse share.ngts_tick/share.trans",
            "replay_source": "PostgreSQL stock_l2_daily_features_current derived from ClickHouse",
            "sector_membership": "point-in-time rows using current stable Tushare industry taxonomy",
            "first_date": base["trade_date"].min().date().isoformat(),
            "last_date": base["trade_date"].max().date().isoformat(),
            "trade_days": int(base["trade_date"].nunique()),
            "stocks": int(base["code"].nunique()),
            "sectors": int(base["sector_code"].nunique()),
        },
        "noise_filter": {
            "mainboard_only": True,
            "exclude_st": True,
            "minimum_history_days_20": 15,
            "minimum_median_daily_turnover": PRIMARY_LIQUIDITY_FLOOR,
            "maximum_limit_like_days_in_20": 2,
            "minimum_core_members_per_sector": 5,
            "leader_definition": "top2 dynamic composite of 20d liquidity, 5d CH flow, 5d relative return and buy ratio",
            "midline_definition": "next3 largest 20d-liquidity stocks after dynamic leaders",
            "market_cap_limitation": "market cap unavailable in CH daily features; liquidity capacity is the midline proxy",
        },
        "coverage": {
            "eligible_stock_days": int(len(roles)),
            "eligible_stocks": int(roles["code"].nunique()),
            "eligible_sectors": int(roles["sector_code"].nunique()),
            "sector_role_days": int(len(sectors)),
        },
        "temporal_validation": {
            "method": "chronological_70_30",
            "development_first_date": trade_dates[0].date().isoformat(),
            "development_last_date": trade_dates[split_index - 1].date().isoformat(),
            "holdout_first_date": split_date.date().isoformat(),
            "holdout_last_date": trade_dates[-1].date().isoformat(),
            "event_deduplication": "keep first signal per sector in each 5-session cluster",
            "label": "next five trading sessions compounded sector return > 0",
        },
        "event_results": {signal: event_metrics(sectors, signal) for signal in signals},
        "role_transitions": role_transition_metrics(roles),
        "conditional_midline_promotion": conditional_midline_promotion(roles, sectors),
        "cycle_structure": persistence_and_recurrence(sectors),
        "liquidity_sensitivity": sensitivity,
        "latest_roles": sectors[sectors["trade_date"].eq(sectors["trade_date"].max())].nlargest(
            20, "leader_big_ratio_5d"
        )[[
            "trade_date", "sector_name", "leader_names", "midline_names",
            "leader_big_ratio_5d", "midline_big_ratio_5d", "leader_ignition",
            "leader_to_midline_gap", "leader_midline_sync", "rank_acceleration",
        ]].to_dict("records"),
        "raw_ch_crosscheck": raw_ch_crosscheck(roles) if raw_crosscheck else {"skipped": True},
        "limitations": [
            "124 sessions cover about six months but not a full bull/bear market cycle",
            "Tushare industry has full history; custom CPU/storage concepts have only about 34 sessions and are excluded from probability claims",
            "roles are dynamic flow/liquidity roles, not permanent fundamental labels",
            "event statistics are research probabilities, not account returns or buy signals",
        ],
    }
    return payload


def pct(value: object) -> str:
    return "—" if value is None else f"{float(value):.1%}"


def render(payload: Mapping) -> str:
    lines = [
        "# 板块龙头／中军轮动规律审计", "",
        f"数据：{payload['data_provenance']['first_date']} 至 {payload['data_provenance']['last_date']}，"
        f"{payload['data_provenance']['trade_days']}个交易日。", "",
        "只研究主板、非ST、20日中位日成交额不低于1亿元且极端涨跌日较少的高容量股票。", "",
        "| 形态 | 留出事件 | 板块5日上涨率 | 相对基准提升 | 板块5日均值 | 中军5日均值 |", 
        "|---|---:|---:|---:|---:|---:|",
    ]
    labels = {
        "leader_ignition": "龙头资金点火",
        "leader_to_midline_gap": "龙头先动／中军未动",
        "leader_midline_sync": "龙头中军同步",
        "rank_acceleration": "龙头资金排名加速",
        "leader_without_breadth": "只有龙头／中军反向",
        "leader_underreaction": "龙头资金先行／价格未反应",
        "midline_early_accumulation": "中军资金先积累／板块未启动",
        "leader_to_midline_handoff": "龙头降温／中军接力",
    }
    for key, value in payload["event_results"].items():
        item = value["holdout"]
        lines.append(
            f"| {labels[key]} | {item['events']} | {pct(item['sector_5d_positive_rate'])} | "
            f"{pct(item['positive_rate_lift'])} | {pct(item['sector_5d_mean'])} | "
            f"{pct(item['midline_5d_mean'])} |"
        )
    cycle = payload["cycle_structure"]
    lines += [
        "", "## 周期结构", "",
        f"- 龙头资金点火复发间隔中位数：{cycle['recurrence_median_sessions']}个交易日。",
        f"- 四分位区间：{cycle['recurrence_q25_sessions']}～{cycle['recurrence_q75_sessions']}日。",
        f"- 间隔变异系数：{cycle['recurrence_coefficient_of_variation']}。",
        "- 固定日历周期只有在复发间隔集中且滞后相关稳定时才成立；否则应解释为状态持续性，不应称为固定轮动周期。",
        "", "## 数据边界", "",
        "- CPU、存储等自定义概念目前只有约34个交易日，未混入半年概率。",
        "- 龙头／中军为逐日动态资金与流动性角色，不是永久基本面称号。",
        "- 本报告未接入正式选股和推送。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Remote-CH sector leader/midline rotation audit")
    parser.add_argument("--skip-raw-crosscheck", action="store_true")
    args = parser.parse_args()
    payload = run(raw_crosscheck=not args.skip_raw_crosscheck)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    REPORT.write_text(render(payload), encoding="utf-8")
    print(json.dumps({
        "status": payload["status"], "coverage": payload["coverage"],
        "event_results": {
            key: value["holdout"] for key, value in payload["event_results"].items()
        },
        "cycle_structure": payload["cycle_structure"],
        "raw_ch_crosscheck": payload["raw_ch_crosscheck"],
        "output": str(OUTPUT), "report": str(REPORT),
    }, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
