"""Build and optionally publish the validated CH trend reserve."""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.ch_trend_reserve import (
    ALGORITHM_VERSION, backtest_passed, build_candidates, make_run_id,
    persist_candidates, publish_watchlist_reserve,
)
from core.ch_mainboard_universe import fetch_mainboard_universe
from core.l2_pg import connection, fetchall_dict

REPORT = ROOT / "data" / "market_hierarchy" / "ch_trend_reserve_latest.json"


def atomic_json(payload: dict) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    temporary = REPORT.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
    temporary.replace(REPORT)


def run_backtest() -> dict:
    """No-lookahead train/validation comparison against same-day mainboard."""
    sql = (ROOT / "sql" / "ch_trend_reserve_backtest.sql").read_text(encoding="utf-8")
    rows = fetchall_dict(sql)
    report: dict = {}
    for row in rows:
        split = row["split"]
        section = {
            "samples": int(row["samples"]), "dates": int(row["dates"]),
        }
        for horizon in ("1d", "3d", "5d"):
            section[horizon] = {
                "candidate_pct": float(row[f"candidate_{horizon}"]),
                "baseline_pct": float(row[f"baseline_{horizon}"]),
                "excess_pct": float(row[f"excess_{horizon}"]),
            }
        report[split] = section
    report["passed"] = backtest_passed(report)
    report["limitations"] = [
        "current mainboard code prefixes are used in historical replay",
        "reserve labels are observations, not buy signals",
        "candidate day uses only information available after that close",
    ]
    return report


def run(as_of: date | None = None, *, publish: bool = False) -> dict:
    started = datetime.now().astimezone()
    full_run, candidates = build_candidates(as_of)
    # Current publication additionally rejects ST/delisted/recent listings.
    # Failure to load the authoritative security master is fail-closed.
    allowed = {
        stock.code for stock in fetch_mainboard_universe(
            full_run["trade_date"], min_listing_calendar_days=90
        )
    }
    candidates = [row for row in candidates if row["code"] in allowed]
    for rank, row in enumerate(candidates, 1):
        row["rank"] = rank
    run_id = make_run_id(full_run["trade_date"])
    backtest = run_backtest()
    persist_candidates(run_id, full_run, candidates, backtest)
    publication = None
    if publish:
        publication = publish_watchlist_reserve(candidates, backtest)
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                """UPDATE ch_trend_reserve_runs
                   SET status='published',watchlist_snapshot_id=%s,
                       completed_at=now() WHERE run_id=%s""",
                (publication["snapshot_id"], run_id),
            )
    else:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE ch_trend_reserve_runs SET completed_at=now() WHERE run_id=%s",
                (run_id,),
            )
    result = {
        "status": "published" if publication else "shadow_ready",
        "run_id": run_id, "algorithm_version": ALGORITHM_VERSION,
        "trade_date": full_run["trade_date"],
        "full_market_expected": int(full_run["expected_count"]),
        "full_market_complete": int(full_run["completed_count"]),
        "full_market_ratio": float(full_run["complete_ratio"]),
        "candidate_count": len(candidates), "backtest": backtest,
        "publication": publication,
        "started_at": started.isoformat(),
        "completed_at": datetime.now().astimezone().isoformat(),
    }
    atomic_json(result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--as-of")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    as_of = datetime.strptime(args.as_of, "%Y%m%d").date() if args.as_of else None
    result = run(as_of, publish=args.publish)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
