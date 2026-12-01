# -*- coding: utf-8 -*-
"""Atomic PostgreSQL administration entry for the protected stock pool.

This module only manages pool membership.  It does not score stocks and does
not modify the locked v5.2/v6.2 engines.  After a successful change it can ask
the existing pool reconciler to publish the authoritative 100-stock MQTT pool.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from typing import Sequence

from core.business_store import snapshot_watchlist
from core.l2_pg import connection
from core.pool_priority import (
    MAX_PROTECTED_STOCKS,
    ensure_locked_pool_table,
    load_protected_stocks,
    reconcile_protected_subscription_pool,
)


CODE_PATTERN = re.compile(r"^[0-9]{6}$")


@dataclass(frozen=True)
class LockedStock:
    code: str
    name: str


def parse_stock(value: str) -> LockedStock:
    """Parse ``CODE:NAME`` while rejecting ambiguous or unsafe input."""
    code, separator, name = str(value).partition(":")
    code = code.strip().split(".", 1)[0]
    name = name.strip()
    if not separator or not CODE_PATTERN.fullmatch(code) or not name:
        raise argparse.ArgumentTypeError("stock must use CODE:NAME, for example 600410:华胜天成")
    return LockedStock(code=code, name=name)


def add_locked_stocks(
    stocks: Sequence[LockedStock], *, reason: str = "user_fixed_pool",
    reconcile: bool = True,
) -> dict:
    """Add/reactivate stocks in one PG transaction and optionally reconcile MQTT."""
    if not stocks:
        raise ValueError("at least one stock is required")
    reason = str(reason or "user_fixed_pool").strip()
    if not reason:
        raise ValueError("reason must not be empty")

    deduplicated: dict[str, LockedStock] = {}
    for stock in stocks:
        if not CODE_PATTERN.fullmatch(stock.code) or not stock.name.strip():
            raise ValueError(f"invalid locked stock: {stock!r}")
        previous = deduplicated.get(stock.code)
        if previous and previous.name != stock.name:
            raise ValueError(f"conflicting names for {stock.code}")
        deduplicated[stock.code] = stock

    ensure_locked_pool_table()
    changed: list[str] = []
    existing: list[str] = []
    with connection() as conn:
        conn.autocommit = False
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("openclaw.pool_locked_codes",))
                snapshot_watchlist(
                    cur,
                    "before fixed-pool add " + ",".join(sorted(deduplicated)),
                )
                cur.execute("SELECT COALESCE(MAX(priority),0) FROM pool_locked_codes")
                next_priority = int(cur.fetchone()[0])
                for stock in deduplicated.values():
                    cur.execute(
                        "SELECT enabled FROM pool_locked_codes WHERE code=%s FOR UPDATE",
                        (stock.code,),
                    )
                    row = cur.fetchone()
                    if row and bool(row[0]):
                        existing.append(stock.code)
                    else:
                        changed.append(stock.code)
                    next_priority += 1
                    cur.execute(
                        """INSERT INTO pool_locked_codes(
                               code,name,priority,reason,enabled,updated_at)
                           VALUES(%s,%s,%s,%s,true,now())
                           ON CONFLICT(code) DO UPDATE SET
                             name=EXCLUDED.name,
                             priority=CASE WHEN pool_locked_codes.enabled
                                           THEN pool_locked_codes.priority
                                           ELSE EXCLUDED.priority END,
                             reason=EXCLUDED.reason,enabled=true,updated_at=now()""",
                        (stock.code, stock.name, next_priority, reason),
                    )
                    cur.execute(
                        """INSERT INTO watchlist(
                               code,name,pool_type,added_date,is_active,pool_tier)
                           VALUES(%s,%s,'locked',current_date,true,'analyze')
                           ON CONFLICT(code) DO UPDATE SET
                             name=EXCLUDED.name,pool_type='locked',
                             is_active=true,pool_tier='analyze'""",
                        (stock.code, stock.name),
                    )
                cur.execute("SELECT count(*) FROM pool_locked_codes WHERE enabled")
                locked_count = int(cur.fetchone()[0])
                if locked_count > MAX_PROTECTED_STOCKS:
                    raise RuntimeError(
                        f"protected pool safety limit exceeded: "
                        f"{locked_count}/{MAX_PROTECTED_STOCKS}"
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True

    subscription = None
    if reconcile:
        snapshot = reconcile_protected_subscription_pool()
        subscription = {
            "count": len(snapshot.stocks),
            "revision": snapshot.revision,
            "stocks": list(snapshot.stocks),
        }
    protected = load_protected_stocks()
    return {
        "added_or_reactivated": changed,
        "already_enabled": existing,
        "locked_count": locked_count,
        "protected_count_with_holdings": len(protected),
        "subscription": subscription,
    }


def remove_locked_stocks(
    codes: Sequence[str], *, reason: str = "user_fixed_pool_prune",
    reconcile: bool = True,
) -> dict:
    """Soft-disable non-held fixed stocks in one recoverable transaction.

    Rows are retained in ``pool_locked_codes`` and can be reactivated later.
    Current holdings are never disabled by this entry point.
    """
    normalized = sorted({str(code).strip().split(".", 1)[0] for code in codes})
    if not normalized or any(not CODE_PATTERN.fullmatch(code) for code in normalized):
        raise ValueError("remove requires one or more valid six-digit codes")
    reason = str(reason or "user_fixed_pool_prune").strip()
    if not reason:
        raise ValueError("reason must not be empty")

    ensure_locked_pool_table()
    removed: list[str] = []
    already_disabled: list[str] = []
    missing: list[str] = []
    held: list[str] = []
    snapshot_id = None
    with connection() as conn:
        conn.autocommit = False
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("openclaw.pool_locked_codes",))
                cur.execute(
                    """SELECT split_part(code,'.',1) FROM current_holdings
                       WHERE shares>0 AND split_part(code,'.',1)=ANY(%s)""",
                    (normalized,),
                )
                held = sorted(str(row[0]) for row in cur.fetchall())
                targets = [code for code in normalized if code not in held]
                if targets:
                    snapshot_id = snapshot_watchlist(
                        cur, "before fixed-pool prune " + ",".join(targets)
                    )
                for code in targets:
                    cur.execute(
                        "SELECT enabled FROM pool_locked_codes WHERE code=%s FOR UPDATE",
                        (code,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        missing.append(code)
                        continue
                    if not bool(row[0]):
                        already_disabled.append(code)
                        continue
                    cur.execute(
                        """UPDATE pool_locked_codes
                           SET enabled=false,reason=%s,updated_at=now()
                           WHERE code=%s""",
                        (reason, code),
                    )
                    cur.execute(
                        """UPDATE watchlist SET is_active=false
                           WHERE code=%s AND NOT EXISTS (
                             SELECT 1 FROM current_holdings h
                             WHERE split_part(h.code,'.',1)=%s AND h.shares>0
                           )""",
                        (code, code),
                    )
                    removed.append(code)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True

    subscription = None
    if reconcile and removed:
        snapshot = reconcile_protected_subscription_pool()
        subscription = {
            "count": len(snapshot.stocks),
            "revision": snapshot.revision,
            "stocks": list(snapshot.stocks),
        }
    return {
        "removed": removed,
        "held_and_protected": held,
        "already_disabled": already_disabled,
        "missing": missing,
        "watchlist_snapshot_id": snapshot_id,
        "subscription": subscription,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--add", action="append", type=parse_stock, metavar="CODE:NAME")
    operation.add_argument("--remove", action="append", metavar="CODE")
    parser.add_argument("--reason", default="user_fixed_pool")
    parser.add_argument("--no-reconcile", action="store_true")
    args = parser.parse_args()
    if args.add:
        result = add_locked_stocks(
            args.add, reason=args.reason, reconcile=not args.no_reconcile
        )
    else:
        result = remove_locked_stocks(
            args.remove, reason=args.reason, reconcile=not args.no_reconcile
        )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
