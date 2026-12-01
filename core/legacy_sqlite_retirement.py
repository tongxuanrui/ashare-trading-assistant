# -*- coding: utf-8 -*-
"""Safely checkpoint and monitor the retired OpenClaw SQLite database."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import time


DB_PATH = Path("./data/openclaw.db")
WAL_PATH = DB_PATH.with_name(DB_PATH.name + "-wal")
HEALTH_PATH = Path("./data/job_health/legacy_sqlite_retirement.json")
LOG_PATH = Path("./logs/legacy_sqlite_retirement.log")


def _write_status(payload: dict) -> None:
    payload["completed_at"] = datetime.now().isoformat(timespec="seconds")
    HEALTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = HEALTH_PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(HEALTH_PATH)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _outside_trading(now: datetime) -> bool:
    if now.weekday() >= 5:
        return True
    hhmm = now.hour * 100 + now.minute
    return hhmm < 915 or 1135 <= hhmm < 1255 or hhmm >= 1510


def retire(*, dry_run: bool = False, stability_seconds: int = 15) -> dict:
    now = datetime.now()
    if not _outside_trading(now):
        raise RuntimeError("legacy SQLite retirement is forbidden during trading")
    if not DB_PATH.exists():
        result = {"status": "retired", "reason": "legacy database is absent"}
        _write_status(result)
        return result

    before = WAL_PATH.stat() if WAL_PATH.exists() else None
    if stability_seconds:
        time.sleep(stability_seconds)
    after = WAL_PATH.stat() if WAL_PATH.exists() else None
    if before and after and (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        raise RuntimeError("legacy SQLite WAL is still changing; checkpoint refused")

    result = {
        "status": "dry_run" if dry_run else "running",
        "database": str(DB_PATH),
        "database_bytes": DB_PATH.stat().st_size,
        "wal_bytes_before": after.st_size if after else 0,
        "write_policy": "legacy_read_only",
    }
    if dry_run:
        _write_status(result)
        return result

    conn = sqlite3.connect(str(DB_PATH), timeout=10, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=10000")
        passive = tuple(conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone())
        result["passive"] = {
            "busy": passive[0],
            "log_frames": passive[1],
            "checkpointed_frames": passive[2],
        }
        if passive[0] == 0 and passive[1] == passive[2]:
            truncate = tuple(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
            result["truncate"] = {
                "busy": truncate[0],
                "log_frames": truncate[1],
                "checkpointed_frames": truncate[2],
            }
        else:
            result["truncate_skipped"] = "active reader/writer or incomplete checkpoint"
    finally:
        conn.close()

    result["wal_bytes_after"] = WAL_PATH.stat().st_size if WAL_PATH.exists() else 0
    result["status"] = "completed" if result["wal_bytes_after"] == 0 else "degraded"
    _write_status(result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--stability-seconds", type=int, default=15)
    args = parser.parse_args()
    try:
        result = retire(
            dry_run=args.dry_run,
            stability_seconds=max(0, args.stability_seconds),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] in {"completed", "retired", "dry_run"} else 2
    except Exception as exc:
        payload = {"status": "failed", "error": str(exc)}
        _write_status(payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
