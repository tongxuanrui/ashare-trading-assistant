"""Backfill the maximum available ClickHouse sector-rotation history.

The job is restartable and deliberately stays outside the locked v5.2/v6.2
engines.  Missing full-market stock features are produced first.  Sector
features are then rebuilt oldest-to-newest so rank changes and 3/5-session
persistence never depend on reverse backfill order.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.l2_daily_features import (
    build_sector_features,
    ensure_schema,
    finish_run,
    new_run,
    sync_tushare_industry_membership,
    upsert_sector_features,
)
from core.l2_pg import fetchall_dict
from core.market_hierarchy import build_hierarchy_snapshot, persist_snapshot
from core.tushare_proxy import get_proxy
from services.l2_daily_feature_service import run as run_daily_features
from services.l2_daily_feature_service import single_instance


PROGRESS = ROOT / "data" / "market_hierarchy" / "sector_rotation_ch_backfill.json"


def _atomic_json(payload: dict) -> None:
    PROGRESS.parent.mkdir(parents=True, exist_ok=True)
    temporary = PROGRESS.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, default=str, indent=2),
        encoding="utf-8",
    )
    temporary.replace(PROGRESS)


def trading_dates(start: date, end: date) -> list[date]:
    frame = get_proxy().trade_cal(
        exchange="SSE",
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
        is_open="1",
        fields="cal_date,is_open",
    )
    if frame is None or frame.empty:
        raise RuntimeError("Tushare trade calendar returned no open sessions")
    return [
        datetime.strptime(str(value), "%Y%m%d").date()
        for value in sorted(frame["cal_date"].astype(str).tolist())
    ]


def ready_dates(start: date, end: date) -> set[date]:
    rows = fetchall_dict(
        """SELECT DISTINCT trade_date FROM l2_feature_runs
           WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
             AND status='ready' AND complete_ratio>=0.96
             AND trade_date BETWEEN %s AND %s""",
        (start, end),
    )
    return {row["trade_date"] for row in rows}


def run(start: date, end: date, *, plan_only: bool = False) -> dict:
    ensure_schema()
    dates = trading_dates(start, end)
    ready_before = ready_dates(start, end)
    missing = [day for day in dates if day not in ready_before]
    state = {
        "status": "planned" if plan_only else "running",
        "started_at": datetime.now().astimezone().isoformat(),
        "start_date": start,
        "end_date": end,
        "target_sessions": len(dates),
        "ready_before": len(ready_before),
        "missing_before": len(missing),
        "completed_backfills": [],
        "failed_backfills": {},
        "sector_recalc_completed": 0,
        "hierarchy_completed": 0,
        "membership_scope": "current_tushare_industry_fixed_taxonomy",
        "membership_limitation": (
            "Historical flows are point-in-time ClickHouse data, while industry "
            "membership uses the current Tushare taxonomy for stable comparison."
        ),
    }
    _atomic_json(state)
    if plan_only:
        return state

    with single_instance("ch"):
        for day in missing:
            state["current_stage"] = "stock_feature_backfill"
            state["current_date"] = day
            _atomic_json(state)
            try:
                payload = run_daily_features(day, "ch")
                state["completed_backfills"].append({
                    "trade_date": day,
                    "complete_ratio": payload["complete_ratio"],
                    "stock_written": payload["stock_written"],
                    "sector_written": payload["sector_written"],
                })
            except Exception as exc:
                state["failed_backfills"][day.isoformat()] = {
                    "error": str(exc),
                    "traceback": traceback.format_exc(limit=5),
                }
            _atomic_json(state)

        ready_after = ready_dates(start, end)
        still_missing = [day for day in dates if day not in ready_after]
        state["ready_after"] = len(ready_after.intersection(dates))
        state["missing_after"] = [day.isoformat() for day in still_missing]
        if still_missing:
            state["status"] = "incomplete"
            state["completed_at"] = datetime.now().astimezone().isoformat()
            _atomic_json(state)
            return state

        # Recalculate every session in chronological order.  Existing sector
        # rows are upserted, making the operation safe to resume or repeat.
        for day in dates:
            state["current_stage"] = "sector_recalculation"
            state["current_date"] = day
            _atomic_json(state)
            run_id = new_run(day, "ClickHouse", "SECTOR_RECALC", 1)
            try:
                membership_rows = sync_tushare_industry_membership(day)
                sectors = build_sector_features(day, "ClickHouse", run_id)
                written = upsert_sector_features(sectors)
                finish_run(
                    run_id,
                    "ready",
                    1,
                    1,
                    metadata={
                        "membership_rows": membership_rows,
                        "sector_rows": len(sectors),
                        "sector_written": written,
                        "chronological_rebuild": True,
                    },
                )
                state["sector_recalc_completed"] += 1
            except Exception as exc:
                finish_run(run_id, "failed", 0, 1, error=str(exc))
                state["status"] = "incomplete"
                state.setdefault("sector_recalc_failures", {})[day.isoformat()] = str(exc)
                state["completed_at"] = datetime.now().astimezone().isoformat()
                _atomic_json(state)
                return state

        for day in dates:
            state["current_stage"] = "hierarchy_replay"
            state["current_date"] = day
            _atomic_json(state)
            try:
                persist_snapshot(build_hierarchy_snapshot(day))
                state["hierarchy_completed"] += 1
            except Exception as exc:
                state.setdefault("hierarchy_failures", {})[day.isoformat()] = str(exc)
            _atomic_json(state)

    state["status"] = "completed" if not state.get("hierarchy_failures") else "completed_with_hierarchy_gaps"
    state["current_stage"] = "done"
    state["current_date"] = None
    state["completed_at"] = datetime.now().astimezone().isoformat()
    _atomic_json(state)
    return state


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="20260202")
    parser.add_argument("--end", default=date.today().strftime("%Y%m%d"))
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    start = datetime.strptime(args.start, "%Y%m%d").date()
    end = datetime.strptime(args.end, "%Y%m%d").date()
    payload = run(start, end, plan_only=args.plan_only)
    print(json.dumps(payload, ensure_ascii=False, default=str))
    return 0 if payload["status"] in {"planned", "completed"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
