# -*- coding: utf-8 -*-
"""动态100只股票池的版本化、原子发布和回滚边界。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Mapping, Sequence

from core.ch_discovery_store import DEFAULT_DB as DISCOVERY_DB, transaction as discovery_transaction
from core.ch_mainboard_universe import bare_code, is_allowed_mainboard_code


OPENCLAW_DB="./data/openclaw.db"


def _is_production_db(path: str) -> bool:
    return Path(path).resolve().as_posix().lower() == Path(
        OPENCLAW_DB
    ).resolve().as_posix().lower()


def _publish_pg_pool(codes: Sequence[str], revision: str) -> None:
    """Atomically replace the PG-authoritative MQTT pool."""
    from core.mqtt_config import publish_subscription_pool

    publish_subscription_pool(codes, revision)


def assemble_pool(
    candidates: Sequence[Mapping],
    pool_size: int=100,
    protected_stocks: Sequence[Mapping]=(),
):
    """Build an exact pool: protected observations first, then ranked stocks."""
    if pool_size<=0:
        raise ValueError("pool_size must be positive")
    out=[]; seen=set()
    for item in protected_stocks:
        code=bare_code(item.get("code"))
        if code in seen or not (len(code)==6 and code.isdigit()):
            continue
        out.append({
            "code":code,
            "name":item.get("name") or "",
            "rank":len(out)+1,
            "member_type":"protected",
            "protected_reason":item.get("reason") or "manual_core",
        })
        seen.add(code)
        if len(out)>=pool_size:
            break
    for item in candidates:
        code=bare_code(item.get("code"))
        if code in seen or not is_allowed_mainboard_code(code): continue
        out.append({"code":code,"name":item.get("name") or "","rank":len(out)+1,
                    "member_type":"candidate","protected_reason":None})
        seen.add(code)
        if len(out)>=pool_size: break
    if len(out)!=pool_size:
        raise RuntimeError(f"cannot assemble exact pool: {len(out)}/{pool_size}")
    return out


def assemble_trend_guarded_pool(
    candidates: Sequence[Mapping],
    incumbent_codes: Sequence[str],
    pool_size: int = 100,
    protected_stocks: Sequence[Mapping] = (),
    discovery_slots: int = 10,
    max_daily_rotation: int = 3,
):
    """Build protected + confirmed-trend + controlled-discovery lanes.

    The stable lane can only replace a confirmed v5.2 bear with a confirmed
    v5.2 bull.  The discovery lane breaks the MQTT/v5.2 circular dependency:
    raw five-day CH flow may enter a small probationary allocation, but only
    by replacing a weak probationary member and under a daily rotation cap.
    A newly protected stock may still evict the dynamic tail because protected
    capacity is authoritative.
    """
    protected = []
    protected_codes = set()
    for item in protected_stocks:
        code = bare_code(item.get("code"))
        if code in protected_codes or not (len(code) == 6 and code.isdigit()):
            continue
        protected.append({
            "code": code,
            "name": item.get("name") or "",
            "rank": len(protected) + 1,
            "member_type": "protected",
            "protected_reason": item.get("reason") or "manual_core",
        })
        protected_codes.add(code)
    if len(protected) >= pool_size:
        if len(protected) != pool_size:
            raise RuntimeError("protected stocks exceed pool size")
        return protected

    candidate_by_code = {
        bare_code(item.get("code")): item
        for item in candidates
        if is_allowed_mainboard_code(item.get("code"))
    }
    incumbents = []
    seen = set(protected_codes)
    for raw_code in incumbent_codes:
        code = bare_code(raw_code)
        if code in seen or not is_allowed_mainboard_code(code):
            continue
        incumbents.append(code)
        seen.add(code)

    dynamic_slots = pool_size - len(protected)
    # New protected observations take capacity from the old dynamic tail.
    incumbents = incumbents[:dynamic_slots]
    if len(incumbents) != dynamic_slots:
        raise RuntimeError(
            f"incumbent dynamic pool incomplete: {len(incumbents)}/{dynamic_slots}"
        )

    observation_count = min(
        max(0, int(discovery_slots)),
        dynamic_slots,
    )
    stable_count = dynamic_slots - observation_count
    stable = list(incumbents[:stable_count])
    observation = list(incumbents[stable_count:])

    def factors(code):
        return candidate_by_code.get(code, {}).get("pool_factors") or {}

    def pool_score(code):
        return float(candidate_by_code.get(code, {}).get("pool_score") or 0.0)

    bearish_stable = [
        code for code in stable if bool(factors(code).get("v52_bearish"))
    ]
    bearish_stable.sort(
        key=lambda code: (
            pool_score(code),
            code,
        )
    )
    bullish_observation = [
        code for code in observation if bool(factors(code).get("pool_bullish"))
    ]
    bullish_observation.sort(key=lambda code: (-pool_score(code), code))

    # First promote already-subscribed, fully confirmed observation members.
    # This changes lanes but not MQTT membership and therefore causes no churn.
    for weak_code, strong_code in zip(bearish_stable, bullish_observation):
        stable[stable.index(weak_code)] = strong_code
        observation[observation.index(strong_code)] = weak_code

    membership = set(protected_codes) | set(stable) | set(observation)
    rotation_budget = max(0, int(max_daily_rotation))
    strict_challengers = [
        item for item in candidates
        if bare_code(item.get("code")) not in membership
        and bool((item.get("pool_factors") or {}).get("pool_bullish"))
    ]
    remaining_bearish = [
        code for code in stable if bool(factors(code).get("v52_bearish"))
    ]
    remaining_bearish.sort(key=lambda code: (pool_score(code), code))
    for weak_code, challenger in zip(
        remaining_bearish[:rotation_budget],
        strict_challengers[:rotation_budget],
    ):
        new_code = bare_code(challenger.get("code"))
        stable[stable.index(weak_code)] = new_code
        membership.remove(weak_code)
        membership.add(new_code)
        rotation_budget -= 1

    # The probationary lane may discover stocks without v5.2 history. It still
    # requires multi-day positive CH flow, current tick confirmation and a
    # non-chasing three-day price window.
    weak_observation = [
        code for code in observation
        if bool(factors(code).get("discovery_weak"))
    ]
    weak_observation.sort(key=lambda code: (pool_score(code), code))
    discovery_challengers = [
        item for item in candidates
        if bare_code(item.get("code")) not in membership
        and bool((item.get("pool_factors") or {}).get("discovery_bullish"))
    ]
    for weak_code, challenger in zip(
        weak_observation[:rotation_budget],
        discovery_challengers[:rotation_budget],
    ):
        new_code = bare_code(challenger.get("code"))
        observation[observation.index(weak_code)] = new_code
        membership.remove(weak_code)
        membership.add(new_code)

    out = list(protected)
    for code in stable + observation:
        item = candidate_by_code.get(code, {})
        out.append({
            "code": code,
            "name": item.get("name") or "",
            "rank": len(out) + 1,
            "member_type": "candidate",
            "protected_reason": None,
        })
    if len(out) != pool_size or len({item["code"] for item in out}) != pool_size:
        raise RuntimeError(f"cannot assemble exact trend-guarded pool: {len(out)}/{pool_size}")
    return out


def assemble_daily_pool(
    candidates: Sequence[Mapping],
    old_pool_codes: Sequence[str],
    new_count: int = 25,
    pool_size: int = 100
) -> tuple:
    """每日换池: 保留旧池75只 + CH新25只 = 100只"""
    old_set = {bare_code(c) for c in old_pool_codes}
    ranked = sorted(candidates, key=lambda x: int(x.get("rank", 999999)))
    
    # Pick new from CH top that aren't already in old pool
    new_picks = []
    seen = set()
    for c in ranked:
        code = bare_code(c.get("code"))
        if code in seen or not is_allowed_mainboard_code(code):
            continue
        if code not in old_set:
            new_picks.append(code)
            seen.add(code)
            if len(new_picks) >= new_count:
                break
    
    # Build members: old pool first, then fill with new picks
    members = []
    old_kept = []
    for c in candidates:
        code = bare_code(c.get("code"))
        if code in seen or not is_allowed_mainboard_code(code):
            continue
        if code in old_set:
            members.append({"code":code,"name":c.get("name",""),"rank":int(c.get("rank",999999)),
                           "member_type":"kept","protected_reason":None})
            old_kept.append(code)
            seen.add(code)
    
    # Fill remaining with new picks (already in seen from above)
    for code in new_picks:
        if code in seen: continue
        found = [c for c in ranked if bare_code(c.get("code"))==code]
        name = found[0].get("name",code) if found else code
        members.append({"code":code,"name":name,"rank":999,"member_type":"new","protected_reason":None})
    
    stats = {"kept":len(old_kept),"new":len(new_picks),"total":len(members)}
    return members, stats


def _version(run_id: str,target_date: str,members: Sequence[Mapping]) -> str:
    payload=json.dumps({"run_id":run_id,"target_date":target_date,"codes":[x["code"] for x in members]},sort_keys=True,separators=(",",":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


def save_pool_version(run_id: str,source_date: str,target_date: str,members: Sequence[Mapping],
                      shadow_mode: bool,discovery_db: str=DISCOVERY_DB) -> str:
    version=_version(run_id,target_date,members); now=datetime.now().isoformat(timespec="seconds")
    with discovery_transaction(discovery_db) as db:
        db.execute("""INSERT OR REPLACE INTO pool_versions(pool_version,run_id,target_date,source_trade_date,status,shadow_mode,member_count,created_at,published_at)
                      VALUES(?,?,?,?,?,?,?,?,?)""",
                   (version,run_id,target_date,source_date,"shadow" if shadow_mode else "prepared",int(shadow_mode),len(members),now,None))
        db.execute("DELETE FROM pool_members WHERE pool_version=?",(version,))
        db.executemany("INSERT INTO pool_members(pool_version,code,name,rank,member_type,protected_reason) VALUES(?,?,?,?,?,?)",
                       [(version,x["code"],x.get("name"),x["rank"],x["member_type"],x.get("protected_reason")) for x in members])
    return version


def _active_codes(db: sqlite3.Connection):
    return sorted({bare_code(r[0]) for r in db.execute("SELECT code FROM watchlist WHERE is_active=1 ORDER BY code")})


def _ensure_snapshot_schema(db: sqlite3.Connection) -> None:
    db.executescript("""
      CREATE TABLE IF NOT EXISTS watchlist_snapshot_header(
        snapshot_id TEXT PRIMARY KEY,
        captured_at TEXT NOT NULL,
        reason TEXT NOT NULL,
        active_count INTEGER NOT NULL,
        codes_sha256 TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS watchlist_snapshot_members(
        snapshot_id TEXT NOT NULL,
        code TEXT NOT NULL,
        name TEXT,
        pool_type TEXT,
        pool_tier TEXT,
        added_date TEXT,
        PRIMARY KEY(snapshot_id,code),
        FOREIGN KEY(snapshot_id) REFERENCES watchlist_snapshot_header(snapshot_id)
      );
    """)


def _snapshot_active_watchlist(db: sqlite3.Connection, captured_at: str, reason: str) -> str:
    rows = db.execute(
        "SELECT code,COALESCE(name,''),COALESCE(pool_type,''),"
        "COALESCE(pool_tier,''),COALESCE(added_date,'') "
        "FROM watchlist WHERE is_active=1 ORDER BY code"
    ).fetchall()
    normalized = [(bare_code(row[0]), *row[1:]) for row in rows]
    digest = hashlib.sha256(
        json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    snapshot_id = f"wl_{captured_at.replace(':','').replace('-','')}_{digest[:12]}"
    db.execute(
        "INSERT OR IGNORE INTO watchlist_snapshot_header VALUES(?,?,?,?,?)",
        (snapshot_id, captured_at, reason, len(normalized), digest),
    )
    db.executemany(
        "INSERT OR IGNORE INTO watchlist_snapshot_members VALUES(?,?,?,?,?,?)",
        [(snapshot_id, *row) for row in normalized],
    )
    return snapshot_id


def _save_fallback_backup(db: sqlite3.Connection, codes: Sequence[str], captured_at: str) -> bool:
    normalized=sorted({bare_code(code) for code in codes})
    if len(normalized)!=100 or not all(is_allowed_mainboard_code(code) for code in normalized):
        return False
    payload=json.dumps({"date":captured_at[:10],"count":100,"codes":normalized},ensure_ascii=False)
    db.execute("""INSERT INTO system_config(key,value,description,updated_at)
                  VALUES('pool_fallback_backup',?,'last known good 100-stock pool',?)
                  ON CONFLICT(key) DO UPDATE SET value=excluded.value,
                  description=excluded.description,updated_at=excluded.updated_at""",(payload,captured_at))
    return True


def production_pool_status(openclaw_db: str=OPENCLAW_DB) -> dict:
    if not _is_production_db(openclaw_db):
        with sqlite3.connect(openclaw_db, timeout=30) as db:
            codes = _active_codes(db)
        valid = (
            len(codes) == 100
            and len(set(codes)) == 100
            and all(is_allowed_mainboard_code(code) for code in codes)
        )
        return {
            "valid": valid,
            "watchlist_count": len(codes),
            "mqtt_default_count": 0,
            "mqtt_subscription_count": 0,
            "sets_equal": valid,
            "source": "test-watchlist",
            "revision": "",
        }

    from core.mqtt_config import get_subscription_snapshot

    snapshot = get_subscription_snapshot()
    codes = list(snapshot.stocks)
    valid = (
        len(codes) == 100
        and len(set(codes)) == 100
        # The published pool may contain protected GEM/STAR observations.
        # Dynamic candidates are constrained at assemble/publish time; the
        # runtime snapshot validator must only enforce an exact A-share pool.
        and all(len(bare_code(code)) == 6 and bare_code(code).isdigit() for code in codes)
    )
    return {
        "valid": valid,
        "watchlist_count": 100,
        "mqtt_default_count": 100,
        "mqtt_subscription_count": len(codes),
        "sets_equal": valid,
        "source": snapshot.source,
        "revision": snapshot.revision,
    }


def restore_fallback_pool(openclaw_db: str=OPENCLAW_DB) -> dict:
    if _is_production_db(openclaw_db):
        from core.mqtt_config import restore_previous_subscription_pool

        snapshot = restore_previous_subscription_pool()
        return {
            "restored": True,
            "count": len(snapshot.stocks),
            "snapshot_id": snapshot.revision,
            "backup_date": snapshot.updated_at[:10],
            "source": snapshot.source,
        }

    db=sqlite3.connect(openclaw_db,timeout=30)
    now=datetime.now().isoformat(timespec="seconds")
    try:
        db.execute("PRAGMA foreign_keys=ON")
        _ensure_snapshot_schema(db)
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT value FROM system_config WHERE key='pool_fallback_backup'").fetchone()
        if not row:
            raise RuntimeError("pool_fallback_backup is missing")
        payload=json.loads(row[0]); codes=[bare_code(x) for x in payload.get("codes",[])]
        if len(codes)!=100 or len(set(codes))!=100 or not all(is_allowed_mainboard_code(x) for x in codes):
            raise RuntimeError("pool_fallback_backup is not an exact valid 100-stock mainboard pool")
        snapshot_id=_snapshot_active_watchlist(db,now,"before fallback pool restore")
        db.execute("UPDATE watchlist SET is_active=0")
        for code in codes:
            existing=db.execute("SELECT code,COALESCE(name,'') FROM watchlist WHERE code=? OR code=? OR code=? "
                                "ORDER BY CASE WHEN code=? THEN 0 ELSE 1 END LIMIT 1",
                                (code,code+".SH",code+".SZ",code)).fetchone()
            if existing:
                db.execute("UPDATE watchlist SET pool_type='fallback',pool_tier='analyze',is_active=1 WHERE code=?",(existing[0],))
                name=existing[1]
            else:
                name=""; db.execute("INSERT INTO watchlist(code,name,pool_type,added_date,is_active,pool_tier) "
                                    "VALUES(?,?,'fallback',date('now'),1,'analyze')",(code,name))
        if _active_codes(db)!=sorted(codes): raise RuntimeError("fallback watchlist verification failed")
        db.commit()
        if _is_production_db(openclaw_db):
            _publish_pg_pool(codes, f"fallback-{payload.get('date') or now[:10]}")
        return {"restored":True,"count":100,"snapshot_id":snapshot_id,"backup_date":payload.get("date")}
    except Exception:
        db.rollback(); raise
    finally:
        db.close()


def publish_live_pool(pool_version: str,members: Sequence[Mapping],
                      openclaw_db: str=OPENCLAW_DB,discovery_db: str=DISCOVERY_DB) -> dict:
    codes=[bare_code(x["code"]) for x in members]
    valid_members=all(
        is_allowed_mainboard_code(item["code"])
        or (
            item.get("member_type")=="protected"
            and len(bare_code(item["code"]))==6
            and bare_code(item["code"]).isdigit()
        )
        for item in members
    )
    if len(codes)!=100 or len(set(codes))!=100 or not valid_members:
        raise RuntimeError(
            "live publish requires exactly 100 unique stocks; "
            "dynamic members must be mainboard and protected members valid A-share codes"
        )
    now=datetime.now().isoformat(timespec="seconds")
    if _is_production_db(openclaw_db):
        from core.mqtt_config import (
            get_subscription_snapshot,
            publish_subscription_pool,
        )

        old_snapshot = get_subscription_snapshot()
        old = list(old_snapshot.stocks)
        published = publish_subscription_pool(codes, pool_version)
        old_set, new_set = set(old), set(codes)
        with discovery_transaction(discovery_db) as audit:
            audit.execute(
                "UPDATE pool_versions SET status='published',published_at=? "
                "WHERE pool_version=?",
                (now, pool_version),
            )
            for code in sorted(old_set | new_set):
                action = (
                    "kept" if code in old_set and code in new_set
                    else ("added" if code in new_set else "removed")
                )
                audit.execute(
                    "INSERT INTO pool_change_log("
                    "pool_version,code,action,reason,created_at"
                    ") VALUES(?,?,?,?,?)",
                    (
                        pool_version,
                        code,
                        action,
                        "PostgreSQL authoritative pool publish",
                        now,
                    ),
                )
        return {
            "pool_version": pool_version,
            "old_snapshot_id": old_snapshot.revision,
            "old_count": len(old),
            "new_count": len(published.stocks),
            "fallback_backup_saved": True,
            "added": sorted(new_set-old_set),
            "removed": sorted(old_set-new_set),
            "source": published.source,
        }

    db=sqlite3.connect(openclaw_db,timeout=30)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        _ensure_snapshot_schema(db)
        db.execute("BEGIN IMMEDIATE")
        old=_active_codes(db)
        old_snapshot_id = _snapshot_active_watchlist(
            db, now, f"before CH pool publish {pool_version}"
        )
        fallback_backup_saved=_save_fallback_backup(db,old,now)
        db.execute("UPDATE watchlist SET is_active=0")
        for item in members:
            code=bare_code(item["code"]); name=item.get("name") or ""
            existing=db.execute("SELECT code FROM watchlist WHERE code=? OR code=? OR code=? ORDER BY CASE WHEN code=? THEN 0 ELSE 1 END LIMIT 1",
                                (code,code+".SH",code+".SZ",code)).fetchone()
            if existing:
                db.execute("UPDATE watchlist SET name=COALESCE(NULLIF(?,''),name),pool_type='dynamic',pool_tier='analyze',is_active=1 WHERE code=?",
                           (name,existing[0]))
            else:
                db.execute("INSERT INTO watchlist(code,name,pool_type,added_date,is_active,pool_tier) VALUES(?,?, 'dynamic',date('now'),1,'analyze')",(code,name))
        if _active_codes(db)!=sorted(codes):
            raise RuntimeError("watchlist verification failed inside transaction")
        db.commit()
    except Exception:
        db.rollback(); raise
    finally:
        db.close()
    old_set=set(old); new_set=set(codes)
    if _is_production_db(openclaw_db):
        _publish_pg_pool(codes, pool_version)
    with discovery_transaction(discovery_db) as audit:
        audit.execute("UPDATE pool_versions SET status='published',published_at=? WHERE pool_version=?",(now,pool_version))
        for code in sorted(old_set|new_set):
            action="kept" if code in old_set and code in new_set else ("added" if code in new_set else "removed")
            audit.execute("INSERT INTO pool_change_log(pool_version,code,action,reason,created_at) VALUES(?,?,?,?,?)",
                          (pool_version,code,action,"atomic dynamic pool publish",now))
    return {"pool_version":pool_version,"old_snapshot_id":old_snapshot_id,
            "old_count":len(old),"new_count":len(codes),
            "fallback_backup_saved":fallback_backup_saved,
            "added":sorted(new_set-old_set),"removed":sorted(old_set-new_set)}
