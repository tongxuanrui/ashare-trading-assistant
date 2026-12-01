"""CH full-market trend discovery reserve.

The full ClickHouse-derived market is used for market and sector context.  A
tradeable-mainboard subset may enter this reserve only after every hard gate
passes.  This is an observation layer; it neither modifies v5.2/v6.2 nor
publishes the MQTT subscription pool.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Mapping, Sequence

from core.business_store import snapshot_watchlist
from core.l2_pg import connection, fetchall_dict, fetchone_dict


ALGORITHM_VERSION = "ch_trend_reserve_v2_fullweek"
MIN_FULL_MARKET_RATIO = 0.96
MIN_BACKTEST_SAMPLES = 500
MIN_BACKTEST_DATES = 30
MAX_RESERVE = 100
MAINBOARD_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")
ROOT = Path(__file__).resolve().parents[1]


def ensure_schema() -> None:
    sql = (ROOT / "sql" / "create_ch_trend_reserve_pg.sql").read_text(encoding="utf-8")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(sql)


def latest_ready_run(as_of: date | None = None) -> dict:
    row = fetchone_dict(
        """SELECT trade_date,expected_count,completed_count,complete_ratio
           FROM l2_feature_runs
           WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
             AND status='ready' AND complete_ratio>=%s
             AND (%s::date IS NULL OR trade_date<=%s::date)
           ORDER BY trade_date DESC,completed_at DESC LIMIT 1""",
        (MIN_FULL_MARKET_RATIO, as_of, as_of),
    )
    if not row:
        raise RuntimeError("no complete ClickHouse full-market feature run")
    return row


def _candidate_sql() -> str:
    return """
    WITH ready_dates AS (
      SELECT DISTINCT trade_date FROM l2_feature_runs
      WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
        AND status='ready' AND complete_ratio>=%s AND trade_date<=%s
      ORDER BY trade_date DESC LIMIT 5
    ), base AS (
      SELECT DISTINCT ON(f.trade_date,f.code)
             f.trade_date,f.code,f.stock_name,f.pct_chg,f.total_turnover,
             f.net_active_amount/NULLIF(f.total_turnover,0) net_ratio_1d,
             f.big_net_300k/NULLIF(f.total_turnover,0) big_ratio_1d
      FROM stock_l2_daily_features f JOIN ready_dates d USING(trade_date)
      WHERE f.source_type='ClickHouse' AND f.completeness_status='COMPLETE'
      ORDER BY f.trade_date,f.code,f.is_official DESC,f.calculated_at DESC
    ), features AS (
      SELECT *,
        AVG(net_ratio_1d) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) net_ratio_3d,
        AVG(net_ratio_1d) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) net_ratio_5d,
        AVG(big_ratio_1d) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) big_ratio_3d,
        AVG(big_ratio_1d) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) big_ratio_5d,
        SUM((net_ratio_1d>0)::int) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) positive_flow_days_5d,
        SUM(pct_chg) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 2 PRECEDING AND CURRENT ROW) pct_chg_3d,
        SUM(pct_chg) OVER(PARTITION BY code ORDER BY trade_date
          ROWS BETWEEN 4 PRECEDING AND CURRENT ROW) pct_chg_5d,
        COUNT(*) OVER(PARTITION BY code) history_days
      FROM base
    ), sectors AS (
      SELECT DISTINCT ON(trade_date,sector_code)
             trade_date,sector_code,sector_name,regime,sector_rank,
             positive_member_ratio,inflow_days_3d,inflow_days_5d
      FROM sector_regime_daily WHERE sector_type='tushare_industry'
      ORDER BY trade_date,sector_code,calculated_at DESC
    ), eligible AS (
      SELECT f.*,s.sector_code,s.sector_name,s.regime sector_regime,
             s.sector_rank,s.positive_member_ratio sector_breadth,
             s.inflow_days_3d sector_inflow_days_3d,
             s.inflow_days_5d sector_inflow_days_5d
      FROM features f
      JOIN sector_stock_membership_daily m
        ON m.trade_date=f.trade_date AND m.stock_code=f.code
       AND m.sector_type='tushare_industry'
      JOIN sectors s ON s.trade_date=f.trade_date AND s.sector_code=m.sector_code
      WHERE f.trade_date=%s AND f.history_days=5
        AND LEFT(f.code,3)=ANY(%s)
        -- 3/5-session active-flow persistence and improvement.
        AND f.net_ratio_1d>0 AND f.net_ratio_3d>0 AND f.net_ratio_5d>0
        AND f.net_ratio_3d>f.net_ratio_5d
        AND f.positive_flow_days_5d>=3
        -- Large orders and total active flow must agree.
        AND f.big_ratio_1d>0 AND f.big_ratio_3d>0 AND f.big_ratio_5d>0
        -- Sector must strengthen with breadth, not one-stock concentration.
        AND (s.regime='persistent_leadership' OR
             (s.sector_rank<=50 AND s.positive_member_ratio>=0.50
              AND s.inflow_days_3d>=2))
        -- Do not chase an already extended move.
        AND f.pct_chg BETWEEN -3 AND 2 AND f.pct_chg_3d BETWEEN -5 AND 4
        AND f.pct_chg_5d BETWEEN -7 AND 6
        -- Liquidity and COMPLETE status are mandatory.
        AND f.total_turnover>=100000000
    ), scored AS (
      SELECT *,
        (CASE WHEN sector_regime='persistent_leadership' THEN 25 ELSE 15 END
         + positive_flow_days_5d*5
         + LEAST(20,100*GREATEST(0,net_ratio_3d-net_ratio_5d))
         + LEAST(10,150*big_ratio_3d)
         + LEAST(5,100*big_ratio_5d)
         + LEAST(10,10*sector_breadth)) evidence_score
      FROM eligible
    )
    SELECT *,ROW_NUMBER() OVER(
      ORDER BY evidence_score DESC,positive_flow_days_5d DESC,
               sector_rank,code) rank
    FROM scored ORDER BY rank LIMIT %s
    """


def build_candidates(as_of: date | None = None, limit: int = MAX_RESERVE) -> tuple[dict, list[dict]]:
    run = latest_ready_run(as_of)
    trade_date = run["trade_date"]
    rows = fetchall_dict(
        _candidate_sql(),
        (MIN_FULL_MARKET_RATIO, trade_date, trade_date,
         list(MAINBOARD_PREFIXES), min(MAX_RESERVE, max(1, int(limit)))),
    )
    return run, rows


def persist_candidates(run_id: str, run: Mapping, rows: Sequence[Mapping], backtest: Mapping) -> None:
    ensure_schema()
    trade_date = run["trade_date"]
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO ch_trend_reserve_runs(
                 run_id,trade_date,status,algorithm_version,full_market_expected,
                 full_market_complete,full_market_ratio,eligible_count,reserve_count,
                 backtest,started_at)
               VALUES(%s,%s,'shadow_ready',%s,%s,%s,%s,%s,%s,%s::jsonb,now())
               ON CONFLICT(run_id) DO NOTHING""",
            (run_id,trade_date,ALGORITHM_VERSION,int(run["expected_count"]),
             int(run["completed_count"]),float(run["complete_ratio"]),len(rows),
             len(rows),json.dumps(backtest,ensure_ascii=False,default=str)),
        )
        cur.execute(
            "DELETE FROM ch_trend_reserve_candidates WHERE trade_date=%s AND algorithm_version=%s",
            (trade_date, ALGORITHM_VERSION),
        )
        for row in rows:
            evidence = {
                "hard_gates": [
                    "active_flow_3d_5d_improving", "big_and_active_same_direction",
                    "sector_strength_with_breadth", "not_chasing",
                    "liquid_and_complete", "backtest_advantage_required",
                ],
                "sector_rank": row["sector_rank"],
                "sector_breadth": row["sector_breadth"],
                "sector_inflow_days_3d": row["sector_inflow_days_3d"],
                "sector_inflow_days_5d": row["sector_inflow_days_5d"],
                "observation_only": True,
            }
            cur.execute(
                """INSERT INTO ch_trend_reserve_candidates(
                     trade_date,code,stock_name,rank,evidence_score,sector_code,
                     sector_name,sector_regime,net_ratio_1d,net_ratio_3d,
                     net_ratio_5d,big_ratio_1d,big_ratio_3d,big_ratio_5d,
                     positive_flow_days_5d,pct_chg_1d,pct_chg_3d,pct_chg_5d,total_turnover,
                     evidence,algorithm_version)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                (trade_date,row["code"],row["stock_name"],row["rank"],
                 row["evidence_score"],row["sector_code"],row["sector_name"],
                 row["sector_regime"],row["net_ratio_1d"],row["net_ratio_3d"],
                 row["net_ratio_5d"],row["big_ratio_1d"],row["big_ratio_3d"],
                 row["big_ratio_5d"],row["positive_flow_days_5d"],row["pct_chg"],
                 row["pct_chg_3d"],row["pct_chg_5d"],row["total_turnover"],
                 json.dumps(evidence,ensure_ascii=False),
                 ALGORITHM_VERSION),
            )


def backtest_passed(report: Mapping) -> bool:
    for split in ("train", "validate"):
        part = report.get(split) or {}
        if int(part.get("samples") or 0) < MIN_BACKTEST_SAMPLES:
            return False
        if int(part.get("dates") or 0) < MIN_BACKTEST_DATES:
            return False
        for horizon in ("1d", "3d", "5d"):
            if float((part.get(horizon) or {}).get("excess_pct") or 0) <= 0:
                return False
    return True


def _protected_rows(cur) -> dict[str, str]:
    cur.execute(
        """SELECT code,COALESCE(name,'') FROM pool_locked_codes WHERE enabled
           UNION
           SELECT code,COALESCE(name,'') FROM current_positions WHERE quantity>0
           UNION
           SELECT m.code,COALESCE(w.name,l.name,'')
           FROM mqtt_subscription_pool m
           LEFT JOIN watchlist w USING(code)
           LEFT JOIN pool_locked_codes l USING(code)"""
    )
    return {str(code)[:6]: str(name or "") for code, name in cur.fetchall()}


def publish_watchlist_reserve(rows: Sequence[Mapping], report: Mapping) -> dict:
    if not backtest_passed(report):
        raise RuntimeError("trend reserve backtest gate did not pass")
    candidates = {str(row["code"])[:6]: str(row.get("stock_name") or "") for row in rows}
    with connection() as conn, conn.cursor() as cur:
        snapshot_id = snapshot_watchlist(cur, "before CH trend-reserve soft rotation")
        protected = _protected_rows(cur)
        cur.execute("SELECT code FROM mqtt_subscription_pool")
        mqtt_codes = {str(row[0])[:6] for row in cur.fetchall()}
        target = set(protected) | set(candidates)
        if len(target) < 100:
            raise RuntimeError(f"protected + trend reserve unexpectedly small: {len(target)}")
        cur.execute("UPDATE watchlist SET is_active=false WHERE is_active=true")
        for code, name in sorted(protected.items()):
            pool_type = "mqtt_top100" if code in mqtt_codes else "locked"
            cur.execute(
                """INSERT INTO watchlist(code,name,pool_type,added_date,is_active,pool_tier)
                   VALUES(%s,%s,%s,current_date,true,'analyze')
                   ON CONFLICT(code) DO UPDATE SET
                     name=COALESCE(NULLIF(EXCLUDED.name,''),watchlist.name),
                     pool_type=EXCLUDED.pool_type,pool_tier='analyze',is_active=true""",
                (code,name,pool_type),
            )
        for code, name in sorted(candidates.items()):
            if code in protected:
                continue
            cur.execute(
                """INSERT INTO watchlist(code,name,pool_type,added_date,is_active,pool_tier)
                   VALUES(%s,%s,'ch_trend_reserve',current_date,true,'reserve')
                   ON CONFLICT(code) DO UPDATE SET
                     name=COALESCE(NULLIF(EXCLUDED.name,''),watchlist.name),
                     pool_type='ch_trend_reserve',pool_tier='reserve',is_active=true""",
                (code,name),
            )
        # The owner explicitly retired the legacy outside-top100 inventory.
        # Keep the production watchlist exact instead of accumulating stale
        # inactive rows after each nightly reserve rotation.  The pre-change
        # snapshot above remains the recovery point.
        cur.execute("DELETE FROM watchlist WHERE is_active=false")
        deleted_count = int(cur.rowcount)
        cur.execute("SELECT code FROM watchlist WHERE is_active")
        actual = {str(row[0])[:6] for row in cur.fetchall()}
        if actual != target:
            raise RuntimeError("watchlist reserve verification failed inside transaction")
    return {
        "snapshot_id": snapshot_id,
        "protected_count": len(protected),
        "candidate_count": len(candidates),
        "active_count": len(target),
        "overlap_count": len(set(protected) & set(candidates)),
        "physically_deleted_stale_count": deleted_count,
    }


def make_run_id(trade_date: date) -> str:
    stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%f")
    digest = hashlib.sha256(f"{trade_date}:{stamp}:{ALGORITHM_VERSION}".encode()).hexdigest()[:12]
    return f"trend_{trade_date:%Y%m%d}_{digest}"
