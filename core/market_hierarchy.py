"""Market -> sector -> stock observation hierarchy.

This is deliberately an evidence/read-model layer.  It does not modify the
locked v5.2/v6.2 engines and does not veto or publish trading signals.  New
classifications stay in SHADOW until replay validation authorises promotion.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import median
from typing import Mapping, Sequence

from core.l2_pg import connection, fetchall_dict, fetchone_dict

ALGORITHM_VERSION = "market_hierarchy_v3_driver_shadow"


def _number(value, default=0.0) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def classify_market(days: Sequence[Mapping]) -> dict:
    """Classify a completed-market sequence without pretending exact foresight."""
    if not days:
        return {"regime": "insufficient_data", "confidence": 0.0,
                "regime_score": 0.0, "evidence": {"reason": "no_market_days"}}
    ordered = sorted(days, key=lambda row: str(row["trade_date"]))
    latest = ordered[-1]
    prior = ordered[-2] if len(ordered) > 1 else latest
    advance = _number(latest.get("advance_ratio"), .5)
    flow_breadth = _number(latest.get("positive_flow_ratio"), .5)
    median_pct = _number(latest.get("median_pct_chg"))
    net_ratio = _number(latest.get("net_active_ratio"))
    big_ratio = _number(latest.get("big_net_ratio"))
    index_pct = _number(latest.get("index_equal_pct"))
    index_return_5d = _number(latest.get("index_equal_return_5d"))
    index_above_ma20 = _number(latest.get("index_above_ma20_ratio"), .5)
    score = (
        (advance - .5) * 90
        + (flow_breadth - .5) * 70
        + max(-4.0, min(4.0, median_pct)) * 6
        + max(-.03, min(.03, net_ratio)) * 500
        + max(-.02, min(.02, big_ratio)) * 400
        + max(-3.0, min(3.0, index_pct)) * 4
        + max(-8.0, min(8.0, index_return_5d)) * 1.5
        + (index_above_ma20 - .5) * 20
    )
    prior_score = _number(prior.get("regime_score"), score)
    if "regime_score" not in prior:
        prior_score = (
            (_number(prior.get("advance_ratio"), .5) - .5) * 90
            + (_number(prior.get("positive_flow_ratio"), .5) - .5) * 70
            + max(-4.0, min(4.0, _number(prior.get("median_pct_chg")))) * 6
        )
    improvement = score - prior_score
    positive_days = sum(
        _number(row.get("advance_ratio"), .5) >= .5 for row in ordered[-5:]
    )
    if score <= -55:
        regime = "broad_selloff"
    elif prior_score <= -25 and improvement >= 18 and advance >= .42:
        regime = "bottoming_attempt"
    elif prior_score < 0 <= score and improvement >= 12:
        regime = "rebound_attempt"
    elif score >= 25 and positive_days >= 3:
        regime = "broad_uptrend"
    elif prior_score >= 25 and improvement <= -18:
        regime = "deterioration_from_strength"
    elif score <= -25:
        regime = "broad_downtrend"
    else:
        regime = "range"
    available = min(1.0, len(ordered) / 5.0)
    separation = min(1.0, abs(score) / 50.0)
    confidence = round((available * .6 + separation * .4), 4)
    return {
        "regime": regime,
        "confidence": confidence,
        "regime_score": round(score, 4),
        "evidence": {
            "days": len(ordered), "positive_days_5d": positive_days,
            "score_change_1d": round(improvement, 4),
            "advance_ratio": advance, "positive_flow_ratio": flow_breadth,
            "median_pct_chg": median_pct, "net_active_ratio": net_ratio,
            "big_net_ratio": big_ratio,
            "index_equal_pct": index_pct,
            "index_equal_return_5d": index_return_5d,
            "index_above_ma20_ratio": index_above_ma20,
            "interpretation": "probabilistic_regime_not_exact_turn_prediction",
            "confidence_scope": "state_classification_strength_not_up_probability",
        },
    }


def classify_sector(row: Mapping, sector_count: int) -> dict:
    rank = int(row.get("sector_rank") or sector_count or 1)
    rank_pct = rank / max(1, sector_count)
    breadth = _number(row.get("positive_member_ratio"), .5)
    big_ratio = _number(row.get("big_net_ratio"))
    inflow3 = int(row.get("inflow_days_3d") or 0)
    inflow5 = int(row.get("inflow_days_5d") or 0)
    change3 = int(row.get("rank_change_3d") or 0)
    concentration = _number(row.get("top3_concentration"))
    leader_strength = _number(row.get("leader_relative_strength"))
    priority = (
        _number(row.get("rotation_score"))
        + breadth * 25 + inflow5 * 4 + max(-10, min(10, change3))
        + max(-10, min(10, leader_strength * 100))
    )
    if rank_pct <= .30 and breadth >= .55 and inflow5 >= 3 and leader_strength >= 0:
        regime = "persistent_leadership"
    elif big_ratio > 0 and breadth >= .50 and change3 >= 3 and inflow3 >= 2:
        regime = "acceleration_attempt"
    elif rank_pct <= .15 and concentration >= .65 and inflow5 >= 4:
        regime = "crowded_leadership"
    elif big_ratio < 0 and breadth < .45 and inflow3 <= 1:
        regime = "broad_outflow"
    else:
        regime = "mixed"
    completeness = _number(row.get("coverage_ratio"))
    confidence = round(min(1.0, completeness) * min(1.0, int(row.get("data_member_count") or 0) / 20), 4)
    return {
        "regime": regime, "confidence": confidence,
        "priority_score": round(priority, 4),
        "evidence": {"rank_percentile": round(rank_pct, 4),
                     "breadth": breadth, "big_net_ratio": big_ratio,
                     "net_active_amount": _number(row.get("net_active_amount")),
                     "big_net_amount": _number(row.get("big_net_amount")),
                     "inflow_days_3d": inflow3, "inflow_days_5d": inflow5,
                     "rank_change_3d": change3,
                     "top3_concentration": concentration,
                     "leader_relative_strength": leader_strength},
    }


def classify_stock(row: Mapping) -> dict:
    days = int(row.get("v52_days") or 0)
    score = _number(row.get("v52_score"))
    slope = _number(row.get("v52_slope"))
    pma20 = _number(row.get("pma20"), 999)
    flow_days = int(row.get("flow_days_positive") or 0)
    big_days = int(row.get("big_flow_days_positive") or 0)
    sector_regime = row.get("sector_regime") or "unknown"
    amp = _number(row.get("amp"))
    if days < 5:
        lane = "history_pending"
    elif score >= 60 and slope > 0 and sector_regime in {
        "persistent_leadership", "acceleration_attempt", "mixed"
    }:
        lane = "v52_rising"
    elif abs(pma20) <= 5 and slope > 0 and flow_days >= 3 and big_days >= 2:
        lane = "low_position_flow_improving"
    elif slope > 0 and score < 60 and flow_days >= 2:
        lane = "v52_recovery"
    elif amp >= 3 and flow_days >= 2:
        lane = "high_amplitude_observation"
    elif slope < 0 and flow_days <= 1 and big_days == 0:
        lane = "weak_score_and_flow"
    else:
        lane = "observe"
    return {
        "lane": lane,
        "observation_status": "PENDING_HISTORY" if days < 5 else "SHADOW",
        "evidence": {"v52_days": days, "v52_score": score,
                     "v52_slope": slope, "pma20": pma20,
                     "flow_days_positive": flow_days,
                     "big_flow_days_positive": big_days,
                     "sector_regime": sector_regime,
                     "not_a_trade_gate": True},
    }


def _market_rows(end_date: date | None = None) -> list[dict]:
    return fetchall_dict(
        """WITH latest_dates AS (
             SELECT DISTINCT trade_date FROM l2_feature_runs
             WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
               AND status='ready' AND complete_ratio>=0.96
               AND (%s::date IS NULL OR trade_date<=%s::date)
             ORDER BY trade_date DESC LIMIT 7
           ), base AS (
             SELECT DISTINCT ON (f.trade_date,f.code)
                    f.trade_date,f.code,f.pct_chg,f.net_active_amount,
                    f.big_net_300k,f.total_turnover
             FROM stock_l2_daily_features f JOIN latest_dates d USING(trade_date)
             WHERE f.source_type='ClickHouse'
               AND f.completeness_status='COMPLETE'
             ORDER BY f.trade_date,f.code,f.is_official DESC,f.calculated_at DESC
           )
           SELECT trade_date,
                  AVG((pct_chg>0)::int)::float AS advance_ratio,
                  percentile_cont(0.5) WITHIN GROUP(ORDER BY pct_chg) AS median_pct_chg,
                  AVG((net_active_amount>0)::int)::float AS positive_flow_ratio,
                  SUM(net_active_amount)/NULLIF(SUM(total_turnover),0) AS net_active_ratio,
                  SUM(big_net_300k)/NULLIF(SUM(total_turnover),0) AS big_net_ratio,
                  COUNT(*) AS stock_count
           FROM base
           GROUP BY trade_date ORDER BY trade_date""",
        (end_date, end_date),
    )


def _index_context(as_of: date) -> dict:
    rows = fetchall_dict(
        """SELECT trade_date,ts_code,close,pct_chg FROM market_index_daily
           WHERE trade_date<=%s AND ts_code=ANY(%s)
           ORDER BY ts_code,trade_date DESC""", (as_of, list(("000001.SH","399001.SZ","399006.SZ")))
    )
    by_code = defaultdict(list)
    for row in rows:
        if len(by_code[row["ts_code"]]) < 20:
            by_code[row["ts_code"]].append(row)
    latest_pct = []
    returns_5d = []
    above_ma20 = []
    for values in by_code.values():
        ordered = list(reversed(values))
        if not ordered:
            continue
        latest_pct.append(_number(ordered[-1].get("pct_chg")))
        if len(ordered) >= 6 and _number(ordered[-6].get("close")) > 0:
            returns_5d.append(
                (_number(ordered[-1]["close"]) / _number(ordered[-6]["close"]) - 1) * 100
            )
        if len(ordered) >= 20:
            ma20 = sum(_number(item["close"]) for item in ordered[-20:]) / 20
            above_ma20.append(_number(ordered[-1]["close"]) >= ma20)
    return {
        "index_equal_pct": sum(latest_pct) / len(latest_pct) if latest_pct else 0.0,
        "index_equal_return_5d": sum(returns_5d) / len(returns_5d) if returns_5d else 0.0,
        "index_above_ma20_ratio": sum(above_ma20) / len(above_ma20) if above_ma20 else .5,
        "index_count": len(latest_pct),
    }


def build_hierarchy_snapshot(trade_date: date | None = None) -> dict:
    market_days = _market_rows(trade_date)
    if not market_days:
        raise RuntimeError("no complete ClickHouse daily features")
    as_of = market_days[-1]["trade_date"]
    market_days[-1].update(_index_context(as_of))
    market = classify_market(market_days)
    latest = market_days[-1]
    sectors = fetchall_dict(
        """SELECT DISTINCT ON (sector_type,sector_code) *
           FROM sector_l2_daily_features
           WHERE trade_date=%s AND source_type='ClickHouse'
             AND sector_type IN ('tushare_industry','custom')
             AND completeness_status='COMPLETE'
           ORDER BY sector_type,sector_code,calculated_at DESC""", (as_of,)
    )
    sector_states = []
    sector_counts = defaultdict(int)
    for row in sectors:
        sector_counts[row["sector_type"]] += 1
    for row in sectors:
        state = classify_sector(row, sector_counts[row["sector_type"]])
        sector_states.append({**row, **state})
    sector_states.sort(key=lambda row: (-row["priority_score"], row["sector_code"]))
    catch_all = {"其他", "其他商业", "综合", "综合类", "未知"}
    industries = [
        row for row in sector_states
        if row["sector_type"] == "tushare_industry"
        and row["sector_name"] not in catch_all
        and int(row.get("data_member_count") or 0) >= 5
    ]
    if market["regime_score"] >= 0:
        driver_ranked = sorted(
            industries,
            key=lambda row: (-_number(row.get("net_active_amount")), row["sector_code"]),
        )
    else:
        driver_ranked = sorted(
            industries,
            key=lambda row: (_number(row.get("net_active_amount")), row["sector_code"]),
        )
    dominant = driver_ranked[0] if driver_ranked else None
    rotation_ranked = sorted(
        industries, key=lambda row: (-row["priority_score"], row["sector_code"])
    )
    theme_ranked = sorted(
        [row for row in sector_states if row["sector_type"] == "custom"
         and int(row.get("data_member_count") or 0) >= 3],
        key=lambda row: (-row["priority_score"], row["sector_code"]),
    )
    mainlines = [
        row for row in sector_states
        if row["regime"] in {"persistent_leadership", "acceleration_attempt"}
    ]
    leadership = (
        "no_leader" if not mainlines else
        "concentrated" if len(mainlines) <= 3 else "fragmented"
    )
    market.update({
        "trade_date": as_of, "advance_ratio": latest.get("advance_ratio"),
        "median_pct_chg": latest.get("median_pct_chg"),
        "positive_flow_ratio": latest.get("positive_flow_ratio"),
        "net_active_ratio": latest.get("net_active_ratio"),
        "big_net_ratio": latest.get("big_net_ratio"),
        "leadership_state": leadership,
        "dominant_sector_code": dominant.get("sector_code") if dominant else None,
        "dominant_sector_name": dominant.get("sector_name") if dominant else None,
    })
    crosscheck = fetchone_dict(
        """SELECT status,compared_count,amount_match_ratio,checked_at
           FROM market_source_crosscheck WHERE trade_date=%s""", (as_of,)
    ) or {"status":"UNVERIFIED","compared_count":0,"amount_match_ratio":None}
    market["evidence"]["cross_source"] = crosscheck
    market["evidence"]["sector_drivers"] = [
        {"name":row["sector_name"],"net_active_amount":row.get("net_active_amount"),
         "breadth":row.get("positive_member_ratio")}
        for row in driver_ranked[:3]
    ]
    market["evidence"]["rotation_leaders"] = [
        {"name":row["sector_name"],"priority_score":row["priority_score"]}
        for row in rotation_ranked[:3]
    ]
    market["evidence"]["theme_observations"] = [
        {"name":row["sector_name"],"members":row.get("data_member_count"),
         "priority_score":row["priority_score"]}
        for row in theme_ranked[:3]
    ]
    memberships = fetchall_dict(
        """SELECT stock_code,sector_code FROM sector_stock_membership_daily
           WHERE trade_date=%s AND sector_type='tushare_industry'""", (as_of,)
    )
    sector_by_code = {row["stock_code"]: row["sector_code"] for row in memberships}
    sector_state_by_code = {row["sector_code"]: row for row in sector_states}
    stocks = fetchall_dict(
        """WITH scores AS (
             SELECT split_part(a.stock_code,'.',1) code,a.stock_name,
                    (a.v5_raw_json->>'l2_date')::date score_date,a.v5_score,
                    a.v5_raw_json,
                    row_number() OVER(PARTITION BY split_part(a.stock_code,'.',1)
                                      ORDER BY (a.v5_raw_json->>'l2_date')::date DESC) rn
             FROM analysis_trail a JOIN pool_locked_codes l
               ON l.code=split_part(a.stock_code,'.',1) AND l.enabled
             WHERE a.pipeline_version='v5.2_daily_snapshot'
               AND a.v5_raw_json ? 'l2_date'
               AND (a.v5_raw_json->>'l2_date')::date<=%s
           ), score_agg AS (
             SELECT code,max(stock_name) stock_name,count(*) v52_days,
                    max(v5_score) FILTER(WHERE rn=1) v52_score,
                    max((v5_raw_json->>'pma20')::float) FILTER(WHERE rn=1) pma20,
                    max((v5_raw_json->>'amp')::float) FILTER(WHERE rn=1) amp,
                    regr_slope(v5_score::float,-rn::float) v52_slope
             FROM scores WHERE rn<=5 GROUP BY code
           ), flows AS (
             SELECT code,count(*) FILTER(WHERE net_active_amount>0) flow_days_positive,
                    count(*) FILTER(WHERE big_net_300k>0) big_flow_days_positive
             FROM (
               SELECT DISTINCT ON (f.trade_date,f.code)
                      f.trade_date,f.code,f.net_active_amount,f.big_net_300k
               FROM stock_l2_daily_features f
               JOIN pool_locked_codes l ON l.code=f.code AND l.enabled
               WHERE f.source_type='ClickHouse' AND f.completeness_status='COMPLETE'
                 AND f.trade_date IN (
                   SELECT DISTINCT trade_date FROM l2_feature_runs
                   WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
                     AND status='ready' AND complete_ratio>=0.96
                     AND trade_date<=%s
                   ORDER BY trade_date DESC LIMIT 5)
               ORDER BY f.trade_date,f.code,f.is_official DESC,f.calculated_at DESC
             ) recent GROUP BY code
           )
           SELECT l.code,l.name,COALESCE(s.v52_days,0) v52_days,s.v52_score,
                  s.v52_slope,s.pma20,s.amp,
                  COALESCE(f.flow_days_positive,0) flow_days_positive,
                  COALESCE(f.big_flow_days_positive,0) big_flow_days_positive
           FROM pool_locked_codes l LEFT JOIN score_agg s USING(code)
           LEFT JOIN flows f USING(code) WHERE l.enabled
           ORDER BY l.priority,l.code""", (as_of, as_of)
    )
    stock_states = []
    for row in stocks:
        sector_code = sector_by_code.get(row["code"])
        sector_state = sector_state_by_code.get(sector_code, {})
        enriched = {**row, "sector_code": sector_code,
                    "sector_regime": sector_state.get("regime", "unknown"),
                    "market_regime": market["regime"]}
        stock_states.append({**enriched, **classify_stock(enriched)})
    return {"trade_date": as_of, "market": market,
            "sectors": sector_states, "stocks": stock_states,
            "algorithm_version": ALGORITHM_VERSION}


def ensure_schema() -> None:
    # Kept local so a fresh installation does not depend on an external psql CLI.
    schema = Path(__file__).resolve().parents[1] / "sql" / "create_market_hierarchy_pg.sql"
    with schema.open("r", encoding="utf-8") as handle:
        sql = handle.read()
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql)


def persist_snapshot(snapshot: Mapping) -> None:
    ensure_schema()
    market = snapshot["market"]
    version = snapshot["algorithm_version"]
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO market_regime_daily(
                 trade_date,regime,confidence,regime_score,advance_ratio,
                 median_pct_chg,positive_flow_ratio,net_active_ratio,big_net_ratio,
                 leadership_state,dominant_sector_code,dominant_sector_name,
                 evidence,algorithm_version,calculated_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,now())
               ON CONFLICT(trade_date) DO UPDATE SET
                 regime=EXCLUDED.regime,confidence=EXCLUDED.confidence,
                 regime_score=EXCLUDED.regime_score,advance_ratio=EXCLUDED.advance_ratio,
                 median_pct_chg=EXCLUDED.median_pct_chg,
                 positive_flow_ratio=EXCLUDED.positive_flow_ratio,
                 net_active_ratio=EXCLUDED.net_active_ratio,big_net_ratio=EXCLUDED.big_net_ratio,
                 leadership_state=EXCLUDED.leadership_state,
                 dominant_sector_code=EXCLUDED.dominant_sector_code,
                 dominant_sector_name=EXCLUDED.dominant_sector_name,
                 evidence=EXCLUDED.evidence,algorithm_version=EXCLUDED.algorithm_version,
                 calculated_at=now()""",
            (snapshot["trade_date"],market["regime"],market["confidence"],
             market["regime_score"],market.get("advance_ratio"),market.get("median_pct_chg"),
             market.get("positive_flow_ratio"),market.get("net_active_ratio"),
             market.get("big_net_ratio"),market["leadership_state"],
             market.get("dominant_sector_code"),market.get("dominant_sector_name"),
             json.dumps(market["evidence"],ensure_ascii=False,default=str),version),
        )
        for row in snapshot["sectors"]:
            cur.execute(
                """INSERT INTO sector_regime_daily(
                     trade_date,sector_type,sector_code,sector_name,regime,confidence,
                     priority_score,sector_rank,positive_member_ratio,big_net_ratio,
                     inflow_days_3d,inflow_days_5d,leader_code,evidence,algorithm_version)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                   ON CONFLICT(trade_date,sector_type,sector_code,algorithm_version)
                   DO UPDATE SET regime=EXCLUDED.regime,confidence=EXCLUDED.confidence,
                     priority_score=EXCLUDED.priority_score,sector_rank=EXCLUDED.sector_rank,
                     positive_member_ratio=EXCLUDED.positive_member_ratio,
                     big_net_ratio=EXCLUDED.big_net_ratio,
                     inflow_days_3d=EXCLUDED.inflow_days_3d,
                     inflow_days_5d=EXCLUDED.inflow_days_5d,
                     leader_code=EXCLUDED.leader_code,evidence=EXCLUDED.evidence,
                     calculated_at=now()""",
                (snapshot["trade_date"],row["sector_type"],row["sector_code"],
                 row["sector_name"],row["regime"],row["confidence"],
                 row["priority_score"],row.get("sector_rank"),
                 row.get("positive_member_ratio"),row.get("big_net_ratio"),
                 row.get("inflow_days_3d"),row.get("inflow_days_5d"),
                 row.get("leader_code"),json.dumps(row["evidence"],ensure_ascii=False),version),
            )
        for row in snapshot["stocks"]:
            cur.execute(
                """INSERT INTO stock_strategy_state_daily(
                     trade_date,code,stock_name,lane,observation_status,v52_score,
                     v52_days,v52_slope,pma20,flow_days_positive,big_flow_days_positive,
                     sector_code,sector_regime,market_regime,evidence,algorithm_version)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                   ON CONFLICT(trade_date,code,algorithm_version) DO UPDATE SET
                     stock_name=EXCLUDED.stock_name,lane=EXCLUDED.lane,
                     observation_status=EXCLUDED.observation_status,
                     v52_score=EXCLUDED.v52_score,v52_days=EXCLUDED.v52_days,
                     v52_slope=EXCLUDED.v52_slope,pma20=EXCLUDED.pma20,
                     flow_days_positive=EXCLUDED.flow_days_positive,
                     big_flow_days_positive=EXCLUDED.big_flow_days_positive,
                     sector_code=EXCLUDED.sector_code,sector_regime=EXCLUDED.sector_regime,
                     market_regime=EXCLUDED.market_regime,evidence=EXCLUDED.evidence,
                     calculated_at=now()""",
                (snapshot["trade_date"],row["code"],row["name"],row["lane"],
                 row["observation_status"],row.get("v52_score"),row["v52_days"],
                 row.get("v52_slope"),row.get("pma20"),row["flow_days_positive"],
                 row["big_flow_days_positive"],row.get("sector_code"),
                 row.get("sector_regime"),row.get("market_regime"),
                 json.dumps(row["evidence"],ensure_ascii=False,default=str),version),
            )
