# -*- coding: utf-8 -*-
"""Owner-aware current-position truth store and reconciliation helpers."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Mapping, Sequence

from core.pool_registry import bare_code, ts_code


DEFAULT_DB = "postgresql"


SCHEMA = """
CREATE TABLE IF NOT EXISTS current_positions(
  owner TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT,
  quantity INTEGER NOT NULL DEFAULT 0,
  available_quantity INTEGER,
  cost_price REAL,
  last_price REAL,
  market_value REAL,
  unrealized_pnl REAL,
  stop_loss REAL,
  take_profit REAL,
  highest_price REAL,
  entry_date TEXT,
  exit_strategy TEXT,
  source TEXT NOT NULL,
  confirmed_at TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(owner,code)
);
CREATE INDEX IF NOT EXISTS idx_current_positions_active ON current_positions(quantity,owner);
CREATE TABLE IF NOT EXISTS position_audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner TEXT NOT NULL,
  code TEXT NOT NULL,
  action TEXT NOT NULL,
  old_json TEXT,
  new_json TEXT,
  source TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS position_truth_state(
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  authoritative INTEGER NOT NULL DEFAULT 0,
  activated_at TEXT,
  activated_by TEXT,
  note TEXT
);
INSERT OR IGNORE INTO position_truth_state(singleton,authoritative) VALUES(1,0);
"""


def connect(db_path: str = DEFAULT_DB):
    """Compatibility connection backed by PostgreSQL; db_path is retired."""
    from core.l2_pg import connect_compat
    return connect_compat()


def ensure_schema(db_path: str = DEFAULT_DB) -> None:
    with connect(db_path) as db:
        db.execute("SELECT 1 FROM current_positions LIMIT 1")


def is_authoritative(db_path: str = DEFAULT_DB) -> bool:
    with connect(db_path) as db:
        row = db.execute("SELECT authoritative FROM position_truth_state WHERE singleton=1").fetchone()
        return bool(row and row[0])


def activate_authoritative_store(*, activated_by: str, note: str, db_path: str = DEFAULT_DB) -> None:
    positions = get_positions(owner=None, db_path=db_path)
    if not positions:
        raise RuntimeError("cannot activate an empty current_positions store")
    if any(not row.get("confirmed_at") for row in positions):
        raise RuntimeError("all active positions must be explicitly confirmed before activation")
    with connect(db_path) as db:
        db.execute(
            "UPDATE position_truth_state SET authoritative=1,activated_at=?,activated_by=?,note=? WHERE singleton=1",
            (datetime.now().astimezone().isoformat(timespec="seconds"), activated_by, note),
        )
        db.commit()


def get_positions(owner: str | None = None, db_path: str = DEFAULT_DB, active_only: bool = True) -> list[dict]:
    where, params = [], []
    if owner is not None and owner != "all":
        where.append("owner=?")
        params.append(owner)
    if active_only:
        where.append("quantity>0")
    clause = " WHERE " + " AND ".join(where) if where else ""
    with connect(db_path) as db:
        return [dict(row) for row in db.execute(f"SELECT * FROM current_positions{clause} ORDER BY owner,code", params)]


def upsert_position(
    *,
    owner: str,
    code: str,
    quantity: int,
    source: str,
    name: str = "",
    available_quantity: int | None = None,
    cost_price: float | None = None,
    last_price: float | None = None,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    highest_price: float | None = None,
    entry_date: str | None = None,
    exit_strategy: str | None = None,
    confirmed_at: str | None = None,
    db_path: str = DEFAULT_DB,
) -> None:
    if not owner or not source:
        raise ValueError("owner and source are required")
    if quantity < 0:
        raise ValueError("quantity cannot be negative")
    code = ts_code(code)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    market_value = quantity * last_price if last_price is not None else None
    unrealized = quantity * (last_price - cost_price) if last_price is not None and cost_price is not None else None
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM current_positions WHERE owner=? AND code=?", (owner, code)).fetchone()
        values = {
            "owner": owner,
            "code": code,
            "name": name,
            "quantity": quantity,
            "available_quantity": available_quantity,
            "cost_price": cost_price,
            "last_price": last_price,
            "market_value": market_value,
            "unrealized_pnl": unrealized,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "highest_price": highest_price,
            "entry_date": entry_date,
            "exit_strategy": exit_strategy,
            "source": source,
            "confirmed_at": confirmed_at,
            "updated_at": now,
        }
        db.execute(
            """INSERT INTO current_positions(
                 owner,code,name,quantity,available_quantity,cost_price,last_price,
                 market_value,unrealized_pnl,stop_loss,take_profit,highest_price,
                 entry_date,exit_strategy,source,confirmed_at,updated_at)
               VALUES(:owner,:code,:name,:quantity,:available_quantity,:cost_price,:last_price,
                 :market_value,:unrealized_pnl,:stop_loss,:take_profit,:highest_price,
                 :entry_date,:exit_strategy,:source,:confirmed_at,:updated_at)
               ON CONFLICT(owner,code) DO UPDATE SET
                 name=excluded.name,quantity=excluded.quantity,
                 available_quantity=excluded.available_quantity,cost_price=excluded.cost_price,
                 last_price=excluded.last_price,market_value=excluded.market_value,
                 unrealized_pnl=excluded.unrealized_pnl,stop_loss=excluded.stop_loss,
                 take_profit=excluded.take_profit,highest_price=excluded.highest_price,
                 entry_date=excluded.entry_date,exit_strategy=excluded.exit_strategy,
                 source=excluded.source,confirmed_at=excluded.confirmed_at,
                 updated_at=excluded.updated_at""",
            values,
        )
        db.execute(
            """INSERT INTO position_audit_log(owner,code,action,old_json,new_json,source,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (
                owner,
                code,
                "insert" if old is None else ("close" if quantity == 0 else "update"),
                json.dumps(dict(old), ensure_ascii=False, default=str) if old else None,
                json.dumps(values, ensure_ascii=False, default=str),
                source,
                now,
            ),
        )
        db.commit()


def legacy_reconciliation(db_path: str = DEFAULT_DB) -> dict:
    """Compare legacy snapshot and latest ledger rows without choosing a winner."""
    with connect(db_path) as db:
        legacy_snapshot: dict[tuple[str, str], dict] = {}
        for row in db.execute(
            "SELECT 'default' owner,code,name,shares,cost_price,"
            "stop_loss,updated_at FROM current_holdings WHERE shares>0"
        ).fetchall():
            legacy_snapshot[
                (row["owner"] or "default", ts_code(row["code"]))
            ] = {key: row[key] for key in (
                "owner", "code", "name", "shares", "cost_price",
                "stop_loss", "updated_at"
            )}
        ledger: dict[tuple[str, str], dict] = {}
        rows = db.execute(
            """SELECT h.* FROM holdings h JOIN(
                 SELECT COALESCE(owner,'default') owner,code,MAX(id) id
                 FROM holdings GROUP BY COALESCE(owner,'default'),code
               ) x ON x.id=h.id"""
        ).fetchall()
        for row in rows:
            if int(row["total_after"] or 0) > 0:
                ledger[
                    (row["owner"] or "default", ts_code(row["code"]))
                ] = {
                    "owner": row["owner"], "code": row["code"],
                    "total_after": row["total_after"]
                }
    keys = sorted(set(legacy_snapshot) | set(ledger))
    conflicts = []
    agreed = []
    for key in keys:
        snap, flow = legacy_snapshot.get(key), ledger.get(key)
        snap_qty = int(snap["shares"] or 0) if snap else 0
        flow_qty = int(flow["total_after"] or 0) if flow else 0
        item = {"owner": key[0], "code": key[1], "snapshot_quantity": snap_qty, "ledger_quantity": flow_qty}
        (agreed if snap and flow and snap_qty == flow_qty else conflicts).append(item)
    return {"agreed": agreed, "conflicts": conflicts, "safe_to_bootstrap": not conflicts and bool(agreed)}


def bootstrap_from_legacy(db_path: str = DEFAULT_DB) -> dict:
    report = legacy_reconciliation(db_path)
    if not report["safe_to_bootstrap"]:
        return {**report, "imported": 0, "status": "blocked_requires_confirmation"}
    imported = 0
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT 'default' owner,code,name,shares,cost_price,stop_loss,updated_at FROM current_holdings WHERE shares>0"
        ).fetchall()
    for row in rows:
        upsert_position(
            owner=row["owner"], code=row["code"], name=row["name"] or "",
            quantity=int(row["shares"] or 0), cost_price=row["cost_price"], stop_loss=row["stop_loss"],
            source="legacy_reconciled", confirmed_at=row["updated_at"], db_path=db_path,
        )
        imported += 1
    return {**report, "imported": imported, "status": "imported"}
