# -*- coding: utf-8 -*-
"""Resumable historical data preparation for strategy replay.

The locked v5.2 engine is always replayed with the authoritative 100-stock
MQTT universe. Full-market L2 daily features are built first so stock and
sector tests can read compact PG rows instead of rescanning raw ticks.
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

from core.channel_b_scanner import recent_trade_dates
from core.l2_daily_features import FEATURE_VERSION
from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy
from services.l2_daily_feature_service import run as run_l2_features
from services.v52_daily_snapshot import produce_historical, producer_lock


STATE_DIR = ROOT / "data" / "strategy_replay"
STATE_PATH = STATE_DIR / "backfill_progress.json"


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    temp.replace(path)


def complete_l2_dates(dates: list[str]) -> set[str]:
    rows = fetchall_dict(
        """SELECT trade_date,count(*) FILTER(
                 WHERE completeness_status='COMPLETE') complete
           FROM stock_l2_daily_features
           WHERE source_type='ClickHouse' AND feature_version=%s
             AND trade_date=ANY(%s::date[])
           GROUP BY trade_date""",
        (FEATURE_VERSION, [datetime.strptime(x, "%Y%m%d").date() for x in dates]),
    )
    return {
        row["trade_date"].strftime("%Y%m%d")
        for row in rows if int(row["complete"] or 0) >= 4500
    }


def complete_v52_dates(dates: list[str]) -> set[str]:
    complete = set()
    for target in dates:
        path = (
            ROOT / "data" / "v52_daily" / "archive"
            / f"v52_{target}_close.json"
        )
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            quality = payload.get("quality") or {}
            if (
                str(quality.get("target_trade_date") or "").replace("-", "")
                == target
                and quality.get("quality_passed")
                and int(quality.get("expected_count") or 0) == 100
            ):
                complete.add(target)
        except (OSError, ValueError):
            continue
    return complete


def update_progress(state: dict, **updates) -> None:
    state.update(updates)
    state["updated_at"] = datetime.now().astimezone().isoformat()
    atomic_json(STATE_PATH, state)


def run_backfill(
    dates: list[str], *, phase: str, v52_batch_size: int = 5
) -> dict:
    state = {
        "status": "running",
        "phase": phase,
        "target_dates": dates,
        "target_count": len(dates),
        "l2_completed": sorted(complete_l2_dates(dates)),
        "v52_completed": sorted(complete_v52_dates(dates)),
        "failures": [],
        "started_at": datetime.now().astimezone().isoformat(),
    }
    update_progress(state)
    try:
        if phase in {"all", "l2"}:
            done = set(state["l2_completed"])
            for target in dates:
                if target in done:
                    continue
                day = datetime.strptime(target, "%Y%m%d").date()
                update_progress(state, current_phase="l2", current_date=target)
                try:
                    result = run_l2_features(day, "ch")
                    if float(result["complete_ratio"]) < .90:
                        raise RuntimeError(f"low L2 coverage: {result}")
                    done.add(target)
                    state["l2_completed"] = sorted(done)
                    update_progress(state)
                except Exception as exc:
                    state["failures"].append({
                        "phase": "l2", "date": target, "error": str(exc),
                    })
                    update_progress(state)

        if phase in {"all", "v52"}:
            done = set(state["v52_completed"])
            missing = [target for target in dates if target not in done]
            with producer_lock():
                for start in range(0, len(missing), max(1, v52_batch_size)):
                    batch = missing[start:start + max(1, v52_batch_size)]
                    update_progress(
                        state, current_phase="v52", current_date=batch[0],
                        current_batch=batch,
                    )
                    try:
                        reports = produce_historical(
                            batch, workers=8, persist=True, locked_pool=False
                        )
                        for report in reports:
                            target = str(report["trade_date"]).replace("-", "")
                            if report["quality"]["quality_passed"]:
                                done.add(target)
                            else:
                                state["failures"].append({
                                    "phase": "v52", "date": target,
                                    "error": "quality_gate_failed",
                                })
                        state["v52_completed"] = sorted(done)
                        update_progress(state)
                    except BaseException as exc:
                        state["failures"].append({
                            "phase": "v52", "date": ",".join(batch),
                            "error": f"{type(exc).__name__}: {exc}",
                            "traceback": traceback.format_exc(),
                        })
                        update_progress(state)

        state["status"] = (
            "ready"
            if (
                (phase == "l2" or len(state["v52_completed"]) == len(dates))
                and (phase == "v52" or len(state["l2_completed"]) == len(dates))
            )
            else "partial"
        )
        update_progress(
            state, current_phase=None, current_date=None, current_batch=None,
            completed_at=datetime.now().astimezone().isoformat(),
        )
        return state
    except BaseException:
        update_progress(
            state, status="failed", fatal_error=traceback.format_exc(),
        )
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--as-of", help="YYYY-MM-DD")
    parser.add_argument("--phase", choices=("all", "l2", "v52"), default="all")
    parser.add_argument("--v52-batch-size", type=int, default=5)
    args = parser.parse_args()
    as_of = (
        datetime.strptime(args.as_of, "%Y-%m-%d").date()
        if args.as_of else date.today()
    )
    dates = recent_trade_dates(
        get_proxy(), as_of=as_of, count=max(1, args.days)
    )
    result = run_backfill(
        dates, phase=args.phase, v52_batch_size=args.v52_batch_size
    )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result["status"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
