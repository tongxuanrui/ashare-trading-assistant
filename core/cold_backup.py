# -*- coding: utf-8 -*-
"""Consistent cold backup for the PG-primary OpenClaw deployment."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

from psycopg2.extensions import parse_dsn

from core.local_secrets import get_l2_pg_dsn


ROOT = Path(".")
BACKUP_ROOT = Path("E:/openclaw_backup")
PG_DUMP = Path("E:/PostgreSQL/18/bin/pg_dump.exe")
LOG_PATH = ROOT / "logs" / "cold_backup.log"
RAW_L2_TABLES = ("l2_trans", "l2_order")
STATE_TABLES = (
    "analysis_trail",
    "current_holdings",
    "current_positions",
    "holdings",
    "l2_daily_summary",
    "l2_feature_runs",
    "l2_flow",
    "market_breadth_daily",
    "market_index_daily",
    "market_regime_daily",
    "market_source_crosscheck",
    "mqtt_runtime_config",
    "mqtt_subscription_pool",
    "mqtt_subscription_pool_history",
    "news_records",
    "pool_locked_codes",
    "position_audit_log",
    "position_truth_state",
    "sector_l2_daily_features",
    "sector_regime_daily",
    "sector_stock_map",
    "sector_stock_membership_daily",
    "stock_l2_daily_features",
    "stock_mention_log",
    "stock_strategy_state_daily",
    "system_config",
    "v52_history_coverage",
    "watchlist",
    "watchlist_snapshot_header",
    "watchlist_snapshot_members",
)
SMALL_SQLITE = (
    Path("./data/ch_discovery.db"),
    Path("./data/youzi.db"),
)


def _sqlite_backup(source: Path, target: Path) -> None:
    source_conn = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True, timeout=30)
    target_conn = sqlite3.connect(str(target))
    try:
        source_conn.backup(target_conn, pages=4096, sleep=0.05)
    finally:
        target_conn.close()
        source_conn.close()


def _pg_dump(target_dir: Path) -> None:
    if not PG_DUMP.exists():
        raise RuntimeError(f"pg_dump not found: {PG_DUMP}")
    dsn = parse_dsn(get_l2_pg_dsn(required=True))
    env = os.environ.copy()
    if dsn.get("password"):
        env["PGPASSWORD"] = dsn["password"]
    common = [
        str(PG_DUMP),
        "--format=custom",
        "--compress=6",
        "--no-owner",
        "--no-privileges",
    ]
    for option in ("host", "port", "dbname", "user"):
        if dsn.get(option):
            flag = "username" if option == "user" else option
            common.extend([f"--{flag}", str(dsn[option])])

    commands = [
        common + [
            "--schema-only",
            "--file",
            str(target_dir / "openclaw_pg_schema.dump"),
        ],
        common + [
            "--data-only",
            "--file",
            str(target_dir / "openclaw_pg_state.dump"),
        ] + [
            value
            for table in STATE_TABLES
            for value in ("--table", f"public.{table}")
        ],
    ]
    for command in commands:
        completed = subprocess.run(
            command,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60 * 60,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"pg_dump failed: {completed.stderr[-2000:]}")


def run() -> dict:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = BACKUP_ROOT / stamp
    temp = Path(tempfile.mkdtemp(prefix=f".{stamp}.", dir=str(BACKUP_ROOT)))
    result = {"status": "running", "started_at": datetime.now().isoformat(timespec="seconds")}
    try:
        for folder in ("core", "services", "config", "rules", "sql"):
            source = ROOT / folder
            if source.exists():
                shutil.copytree(
                    source,
                    temp / folder,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
        for name in ("SOUL.md", "HEARTBEAT.md", "MEMORY.md", "核心文件清单.md"):
            source = ROOT / name
            if source.exists():
                shutil.copy2(source, temp / name)

        _pg_dump(temp)
        sqlite_results = {}
        for source in SMALL_SQLITE:
            if source.exists():
                destination = temp / source.name
                _sqlite_backup(source, destination)
                sqlite_results[source.name] = destination.stat().st_size

        legacy = Path("./data/openclaw.db")
        legacy_wal = legacy.with_name(legacy.name + "-wal")
        quarantine = Path(
            "./data/retired/openclaw_sqlite_20260730_1205"
        )
        manifest = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "postgresql": {
                "schema_dump": "openclaw_pg_schema.dump",
                "state_dump": "openclaw_pg_state.dump",
                "state_tables": list(STATE_TABLES),
                "raw_l2_data_excluded": list(RAW_L2_TABLES),
                "reason": "30-day transient data; recoverable from ClickHouse",
            },
            "sqlite": sqlite_results,
            "legacy_sqlite": {
                "backed_up": False,
                "reason": "retired non-authoritative database; never copy live",
                "path_guard_active": legacy.is_dir(),
                "quarantine_path": str(quarantine) if quarantine.exists() else None,
                "database_bytes": legacy.stat().st_size if legacy.is_file() else 0,
                "wal_bytes": legacy_wal.stat().st_size if legacy_wal.is_file() else 0,
            },
        }
        (temp / "backup_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(target)
        result.update(
            status="completed",
            completed_at=datetime.now().isoformat(timespec="seconds"),
            path=str(target),
            bytes=sum(item.stat().st_size for item in target.rglob("*") if item.is_file()),
        )
    except Exception:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    finally:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        failure = {
            "status": "failed",
            "completed_at": datetime.now().isoformat(timespec="seconds"),
            "error": str(exc),
        }
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(failure, ensure_ascii=False) + "\n")
        print(json.dumps(failure, ensure_ascii=False, indent=2))
        raise SystemExit(1)
