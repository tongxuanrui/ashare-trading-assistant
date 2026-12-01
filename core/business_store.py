"""Shared PostgreSQL access for migrated core business entities."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from core.l2_pg import connection, fetchall, fetchall_dict, fetchone


def active_watchlist(pool_tier: str | None = None) -> list[dict]:
    sql = "SELECT * FROM watchlist WHERE is_active=true"
    params = ()
    if pool_tier:
        sql += " AND pool_tier=%s"
        params = (pool_tier,)
    return fetchall_dict(sql + " ORDER BY code", params)


def active_watchlist_pairs() -> list[tuple[str, str]]:
    return [
        (code, name or "")
        for code, name in fetchall(
            "SELECT code,name FROM watchlist "
            "WHERE is_active=true ORDER BY code"
        )
    ]


def active_watchlist_codes() -> list[str]:
    return [code for code, _ in active_watchlist_pairs()]


def watchlist_name(code: str, default: str = "") -> str:
    row = fetchone("SELECT name FROM watchlist WHERE code=%s", (code,))
    return str(row[0] or default) if row else default


def update_watchlist_flow_tags(values: list[tuple[str, float, str]]) -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE watchlist SET flow_tag=NULL,flow_score=0"
            )
            cur.executemany(
                "UPDATE watchlist SET flow_tag=%s,flow_score=%s "
                "WHERE code=%s",
                values,
            )


def watchlist_counts() -> dict:
    total, active, analyze = fetchone(
        """
        SELECT COUNT(*),COUNT(*) FILTER (WHERE is_active),
               COUNT(*) FILTER (
                 WHERE is_active AND pool_tier='analyze'
               )
        FROM watchlist
        """
    )
    return {
        "total": int(total),
        "active": int(active),
        "analyze": int(analyze),
    }


def active_sector_rows() -> list[dict]:
    return fetchall_dict(
        """
        SELECT * FROM sector_stock_map
        WHERE is_active=true
        ORDER BY sector_name,priority NULLS LAST,stock_code
        """
    )


def active_sector_names() -> list[str]:
    return [
        row[0] for row in fetchall(
            """
            SELECT DISTINCT sector_name FROM sector_stock_map
            WHERE is_active=true ORDER BY sector_name
            """
        )
    ]


def stocks_for_sector(
    sector_name: str, role: str | None = None
) -> list[dict]:
    sql = (
        "SELECT * FROM sector_stock_map "
        "WHERE sector_name=%s AND is_active=true"
    )
    params: tuple = (sector_name,)
    if role:
        sql += " AND stock_role=%s"
        params += (role,)
    return fetchall_dict(
        sql + " ORDER BY priority NULLS LAST,stock_code", params
    )


def sector_codes(sector_name: str) -> list[str]:
    return [
        row["stock_code"] for row in stocks_for_sector(sector_name)
    ]


def sectors_for_stock(code: str) -> list[str]:
    bare = str(code).replace(".SH", "").replace(".SZ", "")
    return [
        row[0] for row in fetchall(
            """
            SELECT DISTINCT sector_name FROM sector_stock_map
            WHERE is_active=true
              AND REPLACE(REPLACE(stock_code,'.SH',''),'.SZ','')=%s
            ORDER BY sector_name
            """,
            (bare,),
        )
    ]


def sector_for_stock(code: str, default: str | None = None):
    sectors = sectors_for_stock(code)
    return sectors[0] if sectors else default


def active_pool_sector_map() -> dict[str, list[str]]:
    rows = fetchall(
        """
        SELECT s.sector_name,s.stock_code
        FROM sector_stock_map s
        JOIN watchlist w
          ON REPLACE(REPLACE(s.stock_code,'.SH',''),'.SZ','')
           = REPLACE(REPLACE(w.code,'.SH',''),'.SZ','')
        WHERE s.is_active=true AND w.is_active=true
        ORDER BY s.sector_name,s.stock_code
        """
    )
    result: dict[str, list[str]] = {}
    for sector, code in rows:
        result.setdefault(sector, []).append(code)
    return result


def snapshot_watchlist(cur, reason: str) -> str:
    """Capture the active PG watchlist inside the caller's transaction."""
    cur.execute(
        """
        SELECT code,COALESCE(name,''),COALESCE(pool_type,''),
               COALESCE(pool_tier,''),added_date
        FROM watchlist WHERE is_active=true ORDER BY code
        """
    )
    rows = cur.fetchall()
    normalized = [
        (
            row[0],
            row[1],
            row[2],
            row[3],
            row[4].isoformat() if row[4] else "",
        )
        for row in rows
    ]
    digest = hashlib.sha256(
        json.dumps(
            normalized, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    captured_at = datetime.now().astimezone()
    snapshot_id = (
        f"wl_{captured_at.strftime('%Y%m%dT%H%M%S%f')}_{digest[:12]}"
    )
    cur.execute(
        """
        INSERT INTO watchlist_snapshot_header(
          snapshot_id,captured_at,reason,active_count,codes_sha256
        ) VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(snapshot_id) DO NOTHING
        """,
        (snapshot_id, captured_at, reason, len(rows), digest),
    )
    cur.executemany(
        """
        INSERT INTO watchlist_snapshot_members(
          snapshot_id,code,name,pool_type,pool_tier,added_date
        ) VALUES(%s,%s,%s,%s,%s,%s)
        ON CONFLICT(snapshot_id,code) DO NOTHING
        """,
        [(snapshot_id, *row) for row in rows],
    )
    return snapshot_id
