# -*- coding: utf-8 -*-
"""Produce PG daily L2 stock and sector features."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.l2_daily_features import (
    build_sector_features, ensure_schema, fetch_ch_stock_features,
    fetch_pg_pool_features, finish_run, listed_a_share_master, new_run,
    sync_tushare_industry_membership, upsert_sector_features,
    upsert_stock_features,
)
from core.mqtt_config import get_subscription_snapshot
from core.l2_pg import connection


@contextmanager
def single_instance(source: str):
    """Hold a PG advisory lock so scheduler/manual runs cannot overlap."""
    lock_name = f"openclaw:l2_daily_features:{source}"
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (lock_name,))
            acquired = bool(cur.fetchone()[0])
        if not acquired:
            raise RuntimeError(f"another {source} feature run is already active")
        try:
            yield
        finally:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(hashtext(%s))", (lock_name,))


def run(trade_date: date, source: str, *, dry_run: bool = False) -> dict:
    ensure_schema()
    all_codes, names = listed_a_share_master()
    if source == "pg":
        pool = get_subscription_snapshot()
        codes = list(pool.stocks)
        source_type, scope = "PG_MQTT", "SUBSCRIPTION_POOL"
    else:
        codes = all_codes
        source_type, scope = "ClickHouse", "FULL_MARKET"
    run_id = new_run(trade_date, source_type, scope, len(codes))
    try:
        rows = (
            fetch_pg_pool_features(trade_date, codes, names, run_id)
            if source == "pg"
            else fetch_ch_stock_features(trade_date, codes, names, run_id)
        )
        complete = sum(row["completeness_status"] == "COMPLETE" for row in rows)
        ratio = complete / max(1, len(codes))
        minimum = .96 if source == "pg" else .90
        if ratio < minimum:
            raise RuntimeError(
                f"feature coverage too low complete={complete}/{len(codes)} ratio={ratio:.2%}"
            )
        stock_written = 0 if dry_run else upsert_stock_features(rows)
        membership_rows = (
            0 if dry_run else sync_tushare_industry_membership(trade_date)
        )
        sectors = [] if dry_run else build_sector_features(trade_date, source_type, run_id)
        sector_written = 0 if dry_run else upsert_sector_features(sectors)
        finish_run(
            run_id, "ready" if not dry_run else "dry_run", complete, len(codes),
            metadata={
                "stock_rows": len(rows), "stock_written": stock_written,
                "membership_rows": membership_rows,
                "sector_rows": len(sectors), "sector_written": sector_written,
            },
        )
        return {
            "run_id": run_id, "trade_date": trade_date.isoformat(),
            "source_type": source_type, "expected": len(codes),
            "complete": complete, "complete_ratio": ratio,
            "stock_written": stock_written, "sector_written": sector_written,
        }
    except Exception as exc:
        finish_run(run_id, "failed", 0, len(codes), error=str(exc))
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=("pg", "ch"), required=True)
    parser.add_argument("--trade-date")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    target = (
        datetime.strptime(args.trade_date, "%Y%m%d").date()
        if args.trade_date else date.today()
    )
    with single_instance(args.source):
        payload = run(target, args.source, dry_run=args.dry_run)
    print(json.dumps(payload, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
