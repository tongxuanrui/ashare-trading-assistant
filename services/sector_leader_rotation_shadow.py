# -*- coding: utf-8 -*-
"""Daily shadow observer for sector leader/midline rotation.

This service is deliberately isolated from production stock selection.  It
reads ClickHouse-derived PostgreSQL daily features, records only the robust
research candidate ``midline_early_accumulation``, and later fills 3/5/7-day
outcomes.  It never changes the watchlist, MQTT pool, V5.2/V6.2, AB scanner or
external notifications.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import math
from pathlib import Path
import sys
from typing import Iterable, Mapping

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.job_health import atomic_json, job_run
from core.l2_pg import connection, fetchall_dict
from services.sector_leader_rotation_audit import (
    PRIMARY_LIQUIDITY_FLOOR,
    add_point_in_time_features,
    add_point_in_time_roles,
    aggregate_sector_role_days,
    is_mainboard,
    wilson,
)


RESEARCH_VERSION = "sector-leader-shadow-v1"
POSITIVE_SIGNAL = "midline_early_accumulation"
OUTPUT_DIR = ROOT / "data" / "research" / "sector_leader_shadow"
LATEST_OUTPUT = OUTPUT_DIR / "latest.json"
METRICS_OUTPUT = OUTPUT_DIR / "metrics.json"
AUDIT_OUTPUT = ROOT / "data" / "strategy_replay" / "sector_leader_rotation_audit.json"
DISABLED_RULES = {
    "leader_ignition": "留出样本未来5日上涨率46.10%，低于同期基准",
    "leader_to_midline_gap": "留出样本上涨率45.71%，不能证明龙头先动可提前预测",
    "leader_midline_sync": "留出样本上涨率49.02%，1亿元口径无正向优势",
    "rank_acceleration": "留出样本上涨率45.86%，属于明显无效的追强来源",
    "leader_without_breadth": "留出样本上涨率43.10%，中军反向时应排除",
    "leader_underreaction": "留出样本上涨率49.02%，只保留研究记录",
    "leader_to_midline_handoff": "上涨率略高但5日均值为负，不生成影子候选",
}


DDL = """
CREATE TABLE IF NOT EXISTS sector_leader_shadow_signals (
    signal_date date NOT NULL,
    sector_code text NOT NULL,
    sector_name text NOT NULL,
    signal_type text NOT NULL,
    observation_mode text NOT NULL DEFAULT 'live',
    leader_codes jsonb NOT NULL DEFAULT '[]'::jsonb,
    leader_names jsonb NOT NULL DEFAULT '[]'::jsonb,
    midline_codes jsonb NOT NULL DEFAULT '[]'::jsonb,
    midline_names jsonb NOT NULL DEFAULT '[]'::jsonb,
    candidate_details jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    evidence_complete boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    research_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (signal_date, sector_code, signal_type, research_version)
);
CREATE INDEX IF NOT EXISTS idx_sector_leader_shadow_signals_active
    ON sector_leader_shadow_signals (signal_date DESC, active, signal_type);

CREATE TABLE IF NOT EXISTS sector_leader_shadow_outcomes (
    signal_date date NOT NULL,
    sector_code text NOT NULL,
    signal_type text NOT NULL,
    horizon integer NOT NULL CHECK (horizon IN (3,5,7)),
    target_date date NOT NULL,
    sector_return double precision,
    sector_relative_return double precision,
    midline_return double precision,
    leader_return double precision,
    positive boolean,
    outperformed boolean,
    observation_mode text NOT NULL DEFAULT 'live',
    research_version text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (signal_date, sector_code, signal_type, horizon, research_version)
);
CREATE INDEX IF NOT EXISTS idx_sector_leader_shadow_outcomes_horizon
    ON sector_leader_shadow_outcomes (horizon, signal_date DESC, signal_type);
"""


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _day(value: object) -> str:
    return pd.Timestamp(value).date().isoformat()


def load_recent_rows(lookback_days: int = 140) -> pd.DataFrame:
    rows = fetchall_dict(
        """WITH latest AS (
               SELECT max(trade_date) AS latest_date
               FROM stock_l2_daily_features_current
               WHERE source_type='ClickHouse'
                 AND completeness_status='COMPLETE'
           )
           SELECT f.trade_date,f.code,f.stock_name,m.sector_code,m.sector_name,
                  f.total_turnover,f.big_net_300k,f.big_net_ratio,
                  f.buy_amount_ratio,f.pct_chg,f.completeness_status
           FROM stock_l2_daily_features_current f
           JOIN sector_stock_membership_daily m
             ON m.trade_date=f.trade_date AND m.stock_code=f.code
            AND m.sector_type='tushare_industry'
           CROSS JOIN latest
           WHERE f.source_type='ClickHouse'
             AND f.completeness_status='COMPLETE'
             AND f.trade_date >= latest.latest_date - (%s * interval '1 day')
           ORDER BY f.code,f.trade_date""",
        (int(lookback_days),),
    )
    frame = pd.DataFrame(rows)
    if frame.empty:
        raise RuntimeError("recent ClickHouse-derived PG feature history is empty")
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


def candidate_details(role_block: pd.DataFrame) -> list[dict]:
    candidates = role_block[role_block["role"].eq("midline")].copy()
    candidates = candidates[
        candidates["big_ratio_5d"].gt(0)
        & candidates["positive_days_5d"].ge(3)
        & candidates["return_5d"].between(-.05, .05)
    ].sort_values(["big_ratio_5d", "leadership_score"], ascending=False)
    result = []
    for row in candidates.itertuples(index=False):
        result.append({
            "code": str(row.code),
            "name": str(row.stock_name),
            "role": "midline",
            "big_net_5d": _number(row.big_net_5d),
            "big_ratio_5d": _number(row.big_ratio_5d),
            "positive_days_5d": int(row.positive_days_5d),
            "return_5d": _number(row.return_5d),
            "turnover_median_20": _number(row.turnover_median_20),
            "leadership_score": _number(row.leadership_score),
            "tradable_for_user": True,
        })
    return result


def build_latest_payload(roles: pd.DataFrame, sectors: pd.DataFrame) -> dict:
    latest = pd.Timestamp(sectors["trade_date"].max())
    latest_sectors = sectors[sectors["trade_date"].eq(latest)].copy()
    selected = latest_sectors[latest_sectors[POSITIVE_SIGNAL]].copy()
    observations = []
    for sector in selected.itertuples(index=False):
        block = roles[
            roles["trade_date"].eq(latest)
            & roles["sector_code"].eq(sector.sector_code)
        ]
        candidates = candidate_details(block)
        evidence = {
            "midline_big_ratio_5d": _number(sector.midline_big_ratio_5d),
            "midline_today_big_net": _number(sector.midline_today_big_net),
            "midline_positive_days_5d": _number(sector.midline_positive_days_5d),
            "midline_flow_acceleration": _number(sector.midline_flow_acceleration),
            "midline_return_5d": _number(sector.midline_return_5d),
            "sector_return_5d": _number(sector.sector_return_5d),
            "leader_big_ratio_5d": _number(sector.leader_big_ratio_5d),
        }
        complete = len(candidates) > 0 and all(
            value is not None for value in evidence.values()
        )
        observations.append({
            "signal_date": latest.date().isoformat(),
            "sector_code": str(sector.sector_code),
            "sector_name": str(sector.sector_name),
            "signal_type": POSITIVE_SIGNAL,
            "leader_codes": list(sector.leader_codes),
            "leader_names": list(sector.leader_names),
            "midline_codes": list(sector.midline_codes),
            "midline_names": list(sector.midline_names),
            "candidates": candidates,
            "evidence": evidence,
            "evidence_complete": complete,
            "decision": "shadow_watch" if complete else "rejected_incomplete",
        })
    observations.sort(
        key=lambda item: item["evidence"].get("midline_flow_acceleration") or -999,
        reverse=True,
    )
    disabled_hits = {
        rule: int(latest_sectors[rule].sum())
        for rule in DISABLED_RULES
        if rule in latest_sectors.columns
    }
    return {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "as_of": latest.date().isoformat(),
        "status": "complete",
        "shadow_only": True,
        "production_connected": False,
        "production_change_authorized": False,
        "research_version": RESEARCH_VERSION,
        "positive_rule": POSITIVE_SIGNAL,
        "disabled_rules": DISABLED_RULES,
        "disabled_rule_hits_today": disabled_hits,
        "sector_count": int(latest_sectors["sector_code"].nunique()),
        "observations": observations,
        "observation_count": len(observations),
        "complete_observation_count": sum(item["evidence_complete"] for item in observations),
    }


def outcome_rows(signals: Iterable[Mapping], sectors: pd.DataFrame) -> list[dict]:
    by_key = {
        (_day(row.trade_date), str(row.sector_code)): row
        for row in sectors.itertuples(index=False)
    }
    trade_dates = sorted(pd.Timestamp(day) for day in sectors["trade_date"].unique())
    date_position = {day.date().isoformat(): index for index, day in enumerate(trade_dates)}
    rows = []
    for signal in signals:
        signal_day = _day(signal["signal_date"])
        sector_code = str(signal["sector_code"])
        source = by_key.get((signal_day, sector_code))
        if source is None or signal_day not in date_position:
            continue
        for horizon in (3, 5, 7):
            target_index = date_position[signal_day] + horizon
            if target_index >= len(trade_dates):
                continue
            sector_return = _number(getattr(source, f"future_sector_return_{horizon}d"))
            relative_return = _number(getattr(source, f"future_sector_relative_{horizon}d"))
            if sector_return is None or relative_return is None:
                continue
            rows.append({
                "signal_date": signal_day,
                "sector_code": sector_code,
                "signal_type": str(signal.get("signal_type") or POSITIVE_SIGNAL),
                "horizon": horizon,
                "target_date": trade_dates[target_index].date().isoformat(),
                "sector_return": sector_return,
                "sector_relative_return": relative_return,
                "midline_return": _number(getattr(source, f"future_midline_return_{horizon}d", None)),
                "leader_return": _number(getattr(source, f"future_leader_return_{horizon}d", None)),
                "positive": sector_return > 0,
                "outperformed": relative_return > 0,
                "observation_mode": str(signal.get("observation_mode") or "live"),
            })
    return rows


def ensure_schema() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)


def persist_signals(payload: Mapping) -> int:
    from psycopg2.extras import Json

    signal_date = payload["as_of"]
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE sector_leader_shadow_signals
                   SET active=false,updated_at=now()
                   WHERE signal_date=%s AND research_version=%s""",
                (signal_date, RESEARCH_VERSION),
            )
            count = 0
            for item in payload["observations"]:
                cur.execute(
                    """INSERT INTO sector_leader_shadow_signals (
                           signal_date,sector_code,sector_name,signal_type,
                           observation_mode,leader_codes,leader_names,midline_codes,
                           midline_names,candidate_details,evidence,evidence_complete,
                           active,research_version
                       ) VALUES (%s,%s,%s,%s,'live',%s,%s,%s,%s,%s,%s,%s,true,%s)
                       ON CONFLICT (signal_date,sector_code,signal_type,research_version)
                       DO UPDATE SET sector_name=excluded.sector_name,
                           leader_codes=excluded.leader_codes,
                           leader_names=excluded.leader_names,
                           midline_codes=excluded.midline_codes,
                           midline_names=excluded.midline_names,
                           candidate_details=excluded.candidate_details,
                           evidence=excluded.evidence,
                           evidence_complete=excluded.evidence_complete,
                           active=true,updated_at=now()""",
                    (
                        item["signal_date"], item["sector_code"], item["sector_name"],
                        item["signal_type"], Json(item["leader_codes"]),
                        Json(item["leader_names"]), Json(item["midline_codes"]),
                        Json(item["midline_names"]), Json(item["candidates"]),
                        Json(item["evidence"]), bool(item["evidence_complete"]),
                        RESEARCH_VERSION,
                    ),
                )
                count += 1
    return count


def load_live_signals(first_date: object) -> list[dict]:
    return fetchall_dict(
        """SELECT signal_date,sector_code,signal_type,observation_mode
           FROM sector_leader_shadow_signals
           WHERE research_version=%s AND active=true AND signal_date >= %s""",
        (RESEARCH_VERSION, _day(first_date)),
    )


def persist_outcomes(rows: Iterable[Mapping]) -> int:
    count = 0
    with connection() as conn:
        with conn.cursor() as cur:
            for row in rows:
                cur.execute(
                    """INSERT INTO sector_leader_shadow_outcomes (
                           signal_date,sector_code,signal_type,horizon,target_date,
                           sector_return,sector_relative_return,midline_return,
                           leader_return,positive,outperformed,observation_mode,
                           research_version
                       ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (signal_date,sector_code,signal_type,horizon,research_version)
                       DO UPDATE SET target_date=excluded.target_date,
                           sector_return=excluded.sector_return,
                           sector_relative_return=excluded.sector_relative_return,
                           midline_return=excluded.midline_return,
                           leader_return=excluded.leader_return,
                           positive=excluded.positive,
                           outperformed=excluded.outperformed,
                           calculated_at=now()""",
                    (
                        row["signal_date"], row["sector_code"], row["signal_type"],
                        row["horizon"], row["target_date"], row["sector_return"],
                        row["sector_relative_return"], row["midline_return"],
                        row["leader_return"], row["positive"], row["outperformed"],
                        row["observation_mode"], RESEARCH_VERSION,
                    ),
                )
                count += 1
    return count


def historical_reference() -> dict:
    if not AUDIT_OUTPUT.exists():
        return {"available": False}
    payload = json.loads(AUDIT_OUTPUT.read_text(encoding="utf-8"))
    result = payload["event_results"][POSITIVE_SIGNAL]["holdout"]
    return {
        "available": True,
        "events": result["events"],
        "positive_rate": result["sector_5d_positive_rate"],
        "positive_rate_lift": result["positive_rate_lift"],
        "sector_return_mean": result["sector_5d_mean"],
        "sector_relative_return_mean": result["sector_relative_5d_mean"],
        "midline_return_mean": result["midline_5d_mean"],
        "wilson95": result["sector_5d_positive_wilson95"],
    }


def live_metrics() -> dict:
    rows = fetchall_dict(
        """SELECT sector_return,sector_relative_return,midline_return,
                  positive,outperformed,target_date
           FROM sector_leader_shadow_outcomes
           WHERE research_version=%s AND signal_type=%s AND horizon=5
             AND observation_mode='live'
           ORDER BY signal_date,sector_code""",
        (RESEARCH_VERSION, POSITIVE_SIGNAL),
    )
    n = len(rows)
    wins = sum(bool(row["positive"]) for row in rows)
    outperforms = sum(bool(row["outperformed"]) for row in rows)
    low, high = wilson(wins, n)
    mean = lambda key: (
        float(np.mean([float(row[key]) for row in rows if row[key] is not None]))
        if any(row[key] is not None for row in rows) else None
    )
    return {
        "events": n,
        "positive_rate": wins / n if n else None,
        "positive_rate_wilson95": [low, high] if n else None,
        "outperform_rate": outperforms / n if n else None,
        "sector_return_mean": mean("sector_return"),
        "sector_relative_return_mean": mean("sector_relative_return"),
        "midline_return_mean": mean("midline_return"),
        "latest_target_date": _day(max(row["target_date"] for row in rows)) if rows else None,
        "eligible_for_production_review": n >= 30,
        "production_change_authorized": False,
    }


def run(*, persist: bool = True, lookback_days: int = 140) -> dict:
    frame = load_recent_rows(lookback_days=lookback_days)
    features = add_point_in_time_features(frame)
    roles = add_point_in_time_roles(features, liquidity_floor=PRIMARY_LIQUIDITY_FLOOR)
    sectors = aggregate_sector_role_days(roles)
    payload = build_latest_payload(roles, sectors)
    payload["data_first_date"] = _day(frame["trade_date"].min())
    payload["data_last_date"] = _day(frame["trade_date"].max())
    payload["input_trade_days"] = int(frame["trade_date"].nunique())
    payload["historical_holdout_reference"] = historical_reference()
    payload["persisted_signals"] = 0
    payload["filled_outcomes"] = 0

    if persist:
        ensure_schema()
        payload["persisted_signals"] = persist_signals(payload)
        live = load_live_signals(sectors["trade_date"].min())
        outcomes = outcome_rows(live, sectors)
        payload["filled_outcomes"] = persist_outcomes(outcomes)
        metrics = {
            "schema_version": 1,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "research_version": RESEARCH_VERSION,
            "shadow_only": True,
            "historical_holdout_reference": payload["historical_holdout_reference"],
            "live_forward_results": live_metrics(),
            "promotion_rule": (
                "只有live前向样本至少30次且滚动指标未恶化，才允许人工评审；"
                "本服务永不自动修改生产规则"
            ),
        }
        atomic_json(METRICS_OUTPUT, metrics)
        payload["live_forward_results"] = metrics["live_forward_results"]
        atomic_json(LATEST_OUTPUT, payload)
        atomic_json(OUTPUT_DIR / "archive" / f"{payload['as_of']}.json", payload)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--lookback-days", type=int, default=140)
    args = parser.parse_args()
    if args.dry_run:
        result = run(persist=False, lookback_days=args.lookback_days)
    else:
        with job_run("sector_leader_rotation_shadow") as state:
            result = run(persist=True, lookback_days=args.lookback_days)
            state["trade_date"] = result["as_of"]
            state["input_dates"] = {
                "first": result["data_first_date"], "last": result["data_last_date"]
            }
            state["output_count"] = result["complete_observation_count"]
            state["artifact"] = str(LATEST_OUTPUT)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
