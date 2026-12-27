# -*- coding: utf-8 -*-
"""Canonical signal, outcome, and execution ledger.

The ledger records locked-engine outputs verbatim.  It does not rescore,
filter, veto, or otherwise alter v5.2/v6.2 decisions.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping, Sequence

from core.pool_registry import bare_code


DEFAULT_DB = "./data/openclaw.db"
EXCHANGE_TZ = timezone(timedelta(hours=8))


def _production_backend(db_path: str) -> bool:
    return str(db_path).replace("\\", "/").lower() == DEFAULT_DB.lower()


SCHEMA = """
CREATE TABLE IF NOT EXISTS data_snapshots(
  snapshot_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  pool_version TEXT NOT NULL,
  engine_name TEXT NOT NULL,
  engine_sha256 TEXT NOT NULL,
  quality_passed INTEGER NOT NULL,
  quality_json TEXT NOT NULL,
  result_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS signal_events(
  signal_id TEXT PRIMARY KEY,
  event_key TEXT NOT NULL UNIQUE,
  trade_date TEXT NOT NULL,
  signal_at TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT,
  pool_version TEXT NOT NULL,
  engine_name TEXT NOT NULL,
  engine_sha256 TEXT NOT NULL,
  raw_result_json TEXT NOT NULL,
  score REAL,
  rank_in_pool INTEGER,
  data_snapshot_id TEXT NOT NULL,
  data_quality_passed INTEGER NOT NULL,
  signal_reason TEXT,
  event_type TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(data_snapshot_id) REFERENCES data_snapshots(snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_signal_events_due ON signal_events(trade_date,code);
CREATE INDEX IF NOT EXISTS idx_signal_events_rank ON signal_events(trade_date,rank_in_pool);
CREATE TABLE IF NOT EXISTS signal_outcomes(
  signal_id TEXT PRIMARY KEY,
  result_date TEXT,
  next_open REAL,
  next_close REAL,
  return_open_close_1d REAL,
  return_close_close_1d REAL,
  return_3d REAL,
  return_5d REAL,
  mfe_1d REAL,
  mae_1d REAL,
  mfe_3d REAL,
  mae_3d REAL,
  benchmark_return REAL,
  sector_return REAL,
  excess_return REAL,
  tradable_at_open INTEGER,
  limit_up_at_open INTEGER,
  limit_down_at_open INTEGER,
  estimated_slippage REAL,
  estimated_fees REAL,
  net_return REAL,
  status TEXT NOT NULL DEFAULT 'pending',
  error TEXT,
  filled_at TEXT,
  FOREIGN KEY(signal_id) REFERENCES signal_events(signal_id)
);
CREATE TABLE IF NOT EXISTS executions(
  execution_id TEXT PRIMARY KEY,
  signal_id TEXT,
  code TEXT NOT NULL,
  side TEXT NOT NULL,
  planned_price REAL,
  actual_price REAL NOT NULL,
  quantity INTEGER NOT NULL,
  fees REAL DEFAULT 0,
  slippage_bps REAL,
  executed_at TEXT NOT NULL,
  source TEXT NOT NULL,
  confirmed INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY(signal_id) REFERENCES signal_events(signal_id)
);
"""


def connect(db_path: str = DEFAULT_DB) -> sqlite3.Connection:
    if _production_backend(db_path):
        from core.l2_pg import connect_compat
        from core.research_pg import ensure_schema as ensure_pg_schema
        ensure_pg_schema()
        return connect_compat()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db


def ensure_schema(db_path: str = DEFAULT_DB) -> None:
    if _production_backend(db_path):
        from core.research_pg import ensure_schema as ensure_pg_schema
        ensure_pg_schema()
        return
    with closing(connect(db_path)) as db:
        db.commit()


def _record_snapshot_events_pg(
    *, completed_at, pool_version, engine_name, engine_sha256, quality,
    results, phase, top_n, strong_score,
) -> dict:
    from core.research_pg import ensure_schema as ensure_pg_schema, transaction

    ensure_pg_schema()
    trade_date = _trade_date(completed_at)
    snapshot_id = _stable_id("snap_", completed_at, pool_version, engine_sha256)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    ordered = sorted(results, key=lambda item: float(item.get("score") or 0), reverse=True)
    inserted = 0
    with transaction() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO data_snapshots(
                     snapshot_id,created_at,trade_date,pool_version,engine_name,engine_sha256,
                     quality_passed,quality_json,result_count)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(snapshot_id) DO NOTHING""",
                (snapshot_id, completed_at, trade_date, pool_version, engine_name,
                 engine_sha256, 1, json.dumps(dict(quality), ensure_ascii=False, default=str),
                 len(results)),
            )
            for rank, result in enumerate(ordered, start=1):
                score = float(result.get("score") or 0)
                event_types: list[tuple[str, str]] = []
                if rank <= top_n:
                    event_types.append((f"top{top_n}", f"rank={rank}/{len(ordered)}"))
                if score >= strong_score:
                    event_types.append(("strong_threshold", f"score={score:g}>={strong_score:g}"))
                if phase == "closing":
                    event_types.append(("closing", "fixed closing cross-section"))
                for event_type, reason in event_types:
                    code = bare_code(result.get("code"))
                    event_key = f"{trade_date}:{code}:{event_type}"
                    signal_id = _stable_id("sig_", event_key, engine_sha256)
                    cur.execute(
                        """INSERT INTO signal_events(
                             signal_id,event_key,trade_date,signal_at,code,name,pool_version,
                             engine_name,engine_sha256,raw_result_json,score,rank_in_pool,
                             data_snapshot_id,data_quality_passed,signal_reason,event_type,created_at)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT(event_key) DO NOTHING""",
                        (signal_id, event_key, trade_date, completed_at, code,
                         result.get("name") or "", pool_version, engine_name, engine_sha256,
                         json.dumps(dict(result), ensure_ascii=False, default=str), score, rank,
                         snapshot_id, 1, reason, event_type, now),
                    )
                    if cur.rowcount:
                        inserted += 1
                        cur.execute(
                            "INSERT INTO signal_outcomes(signal_id,status) VALUES(%s,'pending') ON CONFLICT(signal_id) DO NOTHING",
                            (signal_id,),
                        )
    return {"snapshot_recorded": True, "snapshot_id": snapshot_id, "event_count": inserted}


def _stable_id(prefix: str, *parts: object) -> str:
    raw = "|".join(str(part) for part in parts)
    return prefix + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:28]


def _trade_date(timestamp: str) -> str:
    stamp = datetime.fromisoformat(timestamp)
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(EXCHANGE_TZ)
    return stamp.date().isoformat()


def record_snapshot_events(
    *,
    completed_at: str,
    pool_version: str,
    engine_name: str,
    engine_sha256: str,
    quality: Mapping,
    results: Sequence[Mapping],
    phase: str,
    db_path: str = DEFAULT_DB,
    top_n: int = 2,
    strong_score: float = 80.0,
) -> dict:
    """Record canonical events without turning refreshes into duplicate samples."""
    passed = quality.get("quality_passed")
    if passed is not True and not (type(passed) is int and passed == 1):
        return {"snapshot_recorded": False, "event_count": 0, "reason": "quality_failed"}
    if _production_backend(db_path):
        return _record_snapshot_events_pg(
            completed_at=completed_at, pool_version=pool_version,
            engine_name=engine_name, engine_sha256=engine_sha256,
            quality=quality, results=results, phase=phase,
            top_n=top_n, strong_score=strong_score,
        )
    trade_date = _trade_date(completed_at)
    snapshot_id = _stable_id("snap_", completed_at, pool_version, engine_sha256)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    ordered = sorted(results, key=lambda item: float(item.get("score") or 0), reverse=True)
    inserted = 0
    with closing(connect(db_path)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT OR IGNORE INTO data_snapshots(
                 snapshot_id,created_at,trade_date,pool_version,engine_name,engine_sha256,
                 quality_passed,quality_json,result_count)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                snapshot_id,
                completed_at,
                trade_date,
                pool_version,
                engine_name,
                engine_sha256,
                1,
                json.dumps(dict(quality), ensure_ascii=False, default=str),
                len(results),
            ),
        )
        for rank, result in enumerate(ordered, start=1):
            score = float(result.get("score") or 0)
            event_types: list[tuple[str, str]] = []
            if rank <= top_n:
                event_types.append((f"top{top_n}", f"rank={rank}/{len(ordered)}"))
            if score >= strong_score:
                event_types.append(("strong_threshold", f"score={score:g}>={strong_score:g}"))
            if phase == "closing":
                event_types.append(("closing", "fixed closing cross-section"))
            for event_type, reason in event_types:
                code = bare_code(result.get("code"))
                event_key = f"{trade_date}:{code}:{event_type}"
                signal_id = _stable_id("sig_", event_key, engine_sha256)
                cursor = db.execute(
                    """INSERT OR IGNORE INTO signal_events(
                         signal_id,event_key,trade_date,signal_at,code,name,pool_version,
                         engine_name,engine_sha256,raw_result_json,score,rank_in_pool,
                         data_snapshot_id,data_quality_passed,signal_reason,event_type,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        signal_id,
                        event_key,
                        trade_date,
                        completed_at,
                        code,
                        result.get("name") or "",
                        pool_version,
                        engine_name,
                        engine_sha256,
                        json.dumps(dict(result), ensure_ascii=False, default=str),
                        score,
                        rank,
                        snapshot_id,
                        1,
                        reason,
                        event_type,
                        now,
                    ),
                )
                if cursor.rowcount:
                    inserted += 1
                    db.execute(
                        "INSERT OR IGNORE INTO signal_outcomes(signal_id,status) VALUES(?,'pending')",
                        (signal_id,),
                    )
        db.commit()
    return {"snapshot_recorded": True, "snapshot_id": snapshot_id, "event_count": inserted}


def record_execution(
    *,
    code: str,
    side: str,
    actual_price: float,
    quantity: int,
    executed_at: str,
    source: str,
    signal_id: str | None = None,
    planned_price: float | None = None,
    fees: float = 0.0,
    confirmed: bool = False,
    db_path: str = DEFAULT_DB,
) -> str:
    if side.upper() not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL")
    if actual_price <= 0 or quantity <= 0:
        raise ValueError("actual_price and quantity must be positive")
    slippage = None
    if planned_price and planned_price > 0:
        direction = 1 if side.upper() == "BUY" else -1
        slippage = direction * (actual_price - planned_price) / planned_price * 10000
    execution_id = _stable_id("exe_", code, side, actual_price, quantity, executed_at, source)
    if _production_backend(db_path):
        from core.research_pg import ensure_schema as ensure_pg_schema, transaction
        ensure_pg_schema()
        with transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO executions(
                         execution_id,signal_id,code,side,planned_price,actual_price,quantity,
                         fees,slippage_bps,executed_at,source,confirmed)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT(execution_id) DO UPDATE SET
                         signal_id=EXCLUDED.signal_id,code=EXCLUDED.code,side=EXCLUDED.side,
                         planned_price=EXCLUDED.planned_price,actual_price=EXCLUDED.actual_price,
                         quantity=EXCLUDED.quantity,fees=EXCLUDED.fees,
                         slippage_bps=EXCLUDED.slippage_bps,executed_at=EXCLUDED.executed_at,
                         source=EXCLUDED.source,confirmed=EXCLUDED.confirmed""",
                    (execution_id, signal_id, bare_code(code), side.upper(), planned_price,
                     actual_price, quantity, fees, slippage, executed_at, source, int(confirmed)),
                )
        return execution_id
    with closing(connect(db_path)) as db:
        db.execute(
            """INSERT OR REPLACE INTO executions(
                 execution_id,signal_id,code,side,planned_price,actual_price,quantity,
                 fees,slippage_bps,executed_at,source,confirmed)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                execution_id,
                signal_id,
                bare_code(code),
                side.upper(),
                planned_price,
                actual_price,
                quantity,
                fees,
                slippage,
                executed_at,
                source,
                int(confirmed),
            ),
        )
        db.commit()
    return execution_id
