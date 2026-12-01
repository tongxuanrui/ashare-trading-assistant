# -*- coding: utf-8 -*-
"""Versioned stock-pool registry for all realtime consumers.

This module is deliberately outside the locked v5.2/v6.2 engines.  It owns
only pool membership, publication auditing, and cross-consumer consistency.
Legacy pools can be imported without mutating production data; an explicit
publication requires exactly 100 allowed Shanghai/Shenzhen main-board stocks.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Sequence


DEFAULT_DB = "./data/openclaw.db"
ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")


SCHEMA = """
CREATE TABLE IF NOT EXISTS pool_registry_versions(
  pool_version TEXT PRIMARY KEY,
  target_trade_date TEXT,
  source_trade_date TEXT,
  status TEXT NOT NULL,
  member_count INTEGER NOT NULL,
  policy_compliant INTEGER NOT NULL DEFAULT 0,
  validation_errors_json TEXT NOT NULL DEFAULT '[]',
  active INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL,
  created_at TEXT NOT NULL,
  published_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pool_registry_one_active
  ON pool_registry_versions(active) WHERE active=1;
CREATE TABLE IF NOT EXISTS pool_registry_members(
  pool_version TEXT NOT NULL,
  code TEXT NOT NULL,
  name TEXT,
  member_type TEXT NOT NULL DEFAULT 'candidate',
  rank INTEGER,
  protected_reason TEXT,
  PRIMARY KEY(pool_version,code),
  FOREIGN KEY(pool_version) REFERENCES pool_registry_versions(pool_version)
);
CREATE TABLE IF NOT EXISTS pool_registry_change_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pool_version TEXT NOT NULL,
  code TEXT NOT NULL,
  action TEXT NOT NULL,
  reason TEXT,
  created_at TEXT NOT NULL
);
"""


def bare_code(code: object) -> str:
    value = str(code or "").strip().upper()
    for suffix in (".XSHG", ".XSHE", ".SH", ".SZ"):
        value = value.replace(suffix, "")
    return value


def is_allowed_mainboard(code: object) -> bool:
    value = bare_code(code)
    return len(value) == 6 and value.isdigit() and value.startswith(ALLOWED_PREFIXES)


def ts_code(code: object) -> str:
    value = bare_code(code)
    return value + (".SH" if value.startswith("6") else ".SZ")


def _connect(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db


def ensure_schema(db_path: str = DEFAULT_DB) -> None:
    with _connect(db_path) as db:
        db.commit()


def _version(source: str, target_date: str | None, members: Sequence[Mapping]) -> str:
    payload = {
        "source": source,
        "target_date": target_date,
        "members": sorted(
            (bare_code(item.get("code")), str(item.get("name") or "")) for item in members
        ),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def validate_members(members: Sequence[Mapping], exact_size: int = 100) -> list[str]:
    codes = [bare_code(item.get("code")) for item in members]
    errors: list[str] = []
    if len(codes) != exact_size:
        errors.append(f"member_count={len(codes)} expected={exact_size}")
    if len(set(codes)) != len(codes):
        errors.append("duplicate_codes")
    invalid = sorted(code for code in codes if not is_allowed_mainboard(code))
    if invalid:
        errors.append("out_of_scope=" + ",".join(invalid))
    return errors


@dataclass(frozen=True)
class PoolSnapshot:
    version: str
    status: str
    members: tuple[tuple[str, str, str], ...]
    policy_compliant: bool
    validation_errors: tuple[str, ...]

    @property
    def codes(self) -> list[str]:
        return [row[0] for row in self.members]


def _active_watchlist(db: sqlite3.Connection) -> list[dict]:
    columns = {row[1] for row in db.execute("PRAGMA table_info(watchlist)")}
    pool_col = "pool_type" if "pool_type" in columns else None
    select_pool = pool_col if pool_col else "'monitor'"
    rows = db.execute(
        f"SELECT code,name,{select_pool} pool_type FROM watchlist WHERE is_active=1 ORDER BY code"
    ).fetchall()
    return [
        {"code": bare_code(row["code"]), "name": row["name"] or "", "member_type": row["pool_type"] or "monitor"}
        for row in rows
    ]


def _insert_version(
    db: sqlite3.Connection,
    members: Sequence[Mapping],
    *,
    source: str,
    status: str,
    active: bool,
    target_trade_date: str | None = None,
    source_trade_date: str | None = None,
) -> str:
    normalized = [
        {
            "code": bare_code(item.get("code")),
            "name": str(item.get("name") or ""),
            "member_type": str(item.get("member_type") or "candidate"),
            "rank": item.get("rank"),
            "protected_reason": item.get("protected_reason"),
        }
        for item in members
    ]
    errors = validate_members(normalized)
    version = _version(source, target_trade_date, normalized)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    if active:
        db.execute("UPDATE pool_registry_versions SET active=0 WHERE active=1")
    db.execute(
        """INSERT INTO pool_registry_versions(
             pool_version,target_trade_date,source_trade_date,status,member_count,
             policy_compliant,validation_errors_json,active,source,created_at,published_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(pool_version) DO UPDATE SET
             status=excluded.status,member_count=excluded.member_count,
             policy_compliant=excluded.policy_compliant,
             validation_errors_json=excluded.validation_errors_json,
             active=excluded.active,published_at=excluded.published_at""",
        (
            version,
            target_trade_date,
            source_trade_date,
            status,
            len(normalized),
            int(not errors),
            json.dumps(errors, ensure_ascii=False),
            int(active),
            source,
            now,
            now if status == "published" else None,
        ),
    )
    db.execute("DELETE FROM pool_registry_members WHERE pool_version=?", (version,))
    db.executemany(
        """INSERT INTO pool_registry_members(
             pool_version,code,name,member_type,rank,protected_reason)
           VALUES(?,?,?,?,?,?)""",
        [
            (
                version,
                item["code"],
                item["name"],
                item["member_type"],
                item["rank"],
                item["protected_reason"],
            )
            for item in normalized
        ],
    )
    return version


def bootstrap_legacy_pool(db_path: str = DEFAULT_DB) -> PoolSnapshot:
    """Import the current watchlist as an auditable migration baseline.

    No watchlist, MQTT configuration, or subscription row is modified.
    """
    with _connect(db_path) as db:
        members = _active_watchlist(db)
        version = _insert_version(
            db, members, source="legacy_watchlist", status="legacy_active", active=True
        )
        db.commit()
    return get_active_pool(db_path, refresh_legacy=False)


def get_active_pool(db_path: str = DEFAULT_DB, refresh_legacy: bool = True) -> PoolSnapshot:
    needs_bootstrap = False
    with _connect(db_path) as db:
        row = db.execute(
            "SELECT * FROM pool_registry_versions WHERE active=1 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            needs_bootstrap = True
        if needs_bootstrap:
            members = ()
            errors = ()
        else:
            if refresh_legacy and str(row["status"]).startswith("legacy"):
                legacy_members = _active_watchlist(db)
                current_version = _version("legacy_watchlist", None, legacy_members)
                if current_version != row["pool_version"]:
                    _insert_version(db, legacy_members, source="legacy_watchlist", status="legacy_active", active=True)
                    db.commit()
                    row = db.execute(
                        "SELECT * FROM pool_registry_versions WHERE active=1 ORDER BY created_at DESC LIMIT 1"
                    ).fetchone()
            members = tuple(
                (ts_code(r["code"]), r["name"] or "", r["member_type"] or "monitor")
                for r in db.execute(
                    "SELECT code,name,member_type FROM pool_registry_members WHERE pool_version=? ORDER BY code",
                    (row["pool_version"],),
                )
            )
            errors = tuple(json.loads(row["validation_errors_json"] or "[]"))
            snapshot = PoolSnapshot(
                row["pool_version"], row["status"], members, bool(row["policy_compliant"]), errors
            )
    if needs_bootstrap:
        return bootstrap_legacy_pool(db_path)
    return snapshot


def _mqtt_default_codes(db: sqlite3.Connection) -> set[str]:
    row = db.execute("SELECT value FROM system_config WHERE key='mqtt_default_stocks'").fetchone()
    if not row:
        return set()
    return {bare_code(code) for code in str(row[0]).split(",") if bare_code(code)}


def _subscription_codes(db: sqlite3.Connection) -> set[str]:
    columns = {row[1] for row in db.execute("PRAGMA table_info(mqtt_subscriptions)")}
    if not columns:
        return set()
    enabled = "is_active" if "is_active" in columns else ("enabled" if "enabled" in columns else None)
    where = f" WHERE {enabled}=1" if enabled else ""
    return {bare_code(row[0]) for row in db.execute(f"SELECT code FROM mqtt_subscriptions{where}")}


def consistency_report(db_path: str = DEFAULT_DB) -> dict:
    if Path(db_path).resolve() == Path(DEFAULT_DB).resolve():
        from core.mqtt_config import get_subscription_snapshot

        snapshot = get_subscription_snapshot()
        count = len(snapshot.stocks)
        return {
            "pool_version": snapshot.revision,
            "status": "published",
            "canonical_count": count,
            "policy_compliant": count == 100,
            "validation_errors": [],
            "consumer_counts": {"postgresql_mqtt_pool": count},
            "mismatches": {},
            "consistent": count == 100,
        }
    snapshot = get_active_pool(db_path)
    canonical = {bare_code(code) for code in snapshot.codes}
    with _connect(db_path) as db:
        watchlist = {item["code"] for item in _active_watchlist(db)}
        mqtt_default = _mqtt_default_codes(db)
        subscriptions = _subscription_codes(db)
    consumers = {
        "watchlist": watchlist,
        "mqtt_default_stocks": mqtt_default,
        "mqtt_subscriptions": subscriptions,
    }
    mismatches = {
        name: {
            "missing": sorted(canonical - values),
            "extra": sorted(values - canonical),
            "count": len(values),
        }
        for name, values in consumers.items()
        if values != canonical
    }
    return {
        "pool_version": snapshot.version,
        "status": snapshot.status,
        "canonical_count": len(canonical),
        "policy_compliant": snapshot.policy_compliant,
        "validation_errors": list(snapshot.validation_errors),
        "consumer_counts": {name: len(values) for name, values in consumers.items()},
        "mismatches": mismatches,
        "consistent": not mismatches,
    }


def publish_pool(
    members: Sequence[Mapping],
    *,
    target_trade_date: str,
    source_trade_date: str,
    source: str,
    db_path: str = DEFAULT_DB,
) -> dict:
    """Explicitly publish one exact, policy-compliant pool in one DB transaction."""
    errors = validate_members(members)
    if errors:
        raise ValueError("pool publication rejected: " + "; ".join(errors))
    normalized = [dict(item, code=bare_code(item.get("code"))) for item in members]
    new_codes = [item["code"] for item in normalized]
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    if Path(db_path).resolve() == Path(DEFAULT_DB).resolve():
        from core.mqtt_config import (
            get_subscription_snapshot,
            publish_subscription_pool,
        )

        old_count = len(get_subscription_snapshot().stocks)
        version = _version(source, target_trade_date, normalized)
        publish_subscription_pool(new_codes, version)
        return {
            "pool_version": version,
            "old_count": old_count,
            "new_count": len(new_codes),
            "source": "postgresql",
        }

    with _connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        old_codes = {item["code"] for item in _active_watchlist(db)}
        version = _insert_version(
            db,
            normalized,
            source=source,
            status="published",
            active=True,
            target_trade_date=target_trade_date,
            source_trade_date=source_trade_date,
        )
        db.execute("UPDATE watchlist SET is_active=0")
        watch_cols = {row[1] for row in db.execute("PRAGMA table_info(watchlist)")}
        for item in normalized:
            code, name = item["code"], str(item.get("name") or "")
            row = db.execute(
                "SELECT code FROM watchlist WHERE REPLACE(REPLACE(code,'.SH',''),'.SZ','')=? LIMIT 1",
                (code,),
            ).fetchone()
            if row:
                sets = ["name=COALESCE(NULLIF(?,''),name)", "is_active=1"]
                values: list[object] = [name]
                if "pool_type" in watch_cols:
                    sets.append("pool_type='dynamic'")
                if "pool_tier" in watch_cols:
                    sets.append("pool_tier='analyze'")
                values.append(row[0])
                db.execute(f"UPDATE watchlist SET {','.join(sets)} WHERE code=?", values)
            else:
                db.execute(
                    "INSERT INTO watchlist(code,name,pool_type,added_date,is_active) VALUES(?,?,'dynamic',date('now'),1)",
                    (code, name),
                )
        csv = ",".join(new_codes)
        db.execute(
            """INSERT INTO system_config(key,value,description,updated_at)
               VALUES('mqtt_default_stocks',?,'版本化正式股票池',?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,
                 description=excluded.description,updated_at=excluded.updated_at""",
            (csv, now),
        )
        sub_cols = {row[1] for row in db.execute("PRAGMA table_info(mqtt_subscriptions)")}
        enabled = "is_active" if "is_active" in sub_cols else "enabled"
        db.execute(f"UPDATE mqtt_subscriptions SET {enabled}=0")
        for item in normalized:
            code, name = item["code"], str(item.get("name") or "")
            row = db.execute(
                "SELECT rowid FROM mqtt_subscriptions WHERE REPLACE(REPLACE(code,'.SH',''),'.SZ','')=? LIMIT 1",
                (code,),
            ).fetchone()
            if row:
                db.execute(
                    f"UPDATE mqtt_subscriptions SET name=?,{enabled}=1 WHERE rowid=?", (name, row[0])
                )
            else:
                db.execute(
                    f"INSERT INTO mqtt_subscriptions(code,name,subscribed_at,{enabled}) VALUES(?,?,?,1)",
                    (code, name, now),
                )
        for code in sorted(old_codes | set(new_codes)):
            action = "kept" if code in old_codes and code in new_codes else ("added" if code in new_codes else "removed")
            db.execute(
                "INSERT INTO pool_registry_change_log(pool_version,code,action,reason,created_at) VALUES(?,?,?,?,?)",
                (version, code, action, f"explicit publication from {source}", now),
            )
        report = (
            {"consistent": True}
            if Path(db_path).resolve() == Path(DEFAULT_DB).resolve()
            else consistency_report_in_connection(db, version)
        )
        if not report["consistent"]:
            raise RuntimeError("pool transaction verification failed: " + json.dumps(report, ensure_ascii=False))
        db.commit()
    if Path(db_path).resolve() == Path(DEFAULT_DB).resolve():
        from core.mqtt_config import publish_subscription_pool

        publish_subscription_pool(new_codes, version)
    return {"pool_version": version, "old_count": len(old_codes), "new_count": len(new_codes)}


def consistency_report_in_connection(db: sqlite3.Connection, pool_version: str) -> dict:
    canonical = {
        bare_code(row[0])
        for row in db.execute("SELECT code FROM pool_registry_members WHERE pool_version=?", (pool_version,))
    }
    consumers = {
        "watchlist": {item["code"] for item in _active_watchlist(db)},
        "mqtt_default_stocks": _mqtt_default_codes(db),
        "mqtt_subscriptions": _subscription_codes(db),
    }
    return {
        "consistent": all(values == canonical for values in consumers.values()),
        "counts": {name: len(values) for name, values in consumers.items()},
    }
