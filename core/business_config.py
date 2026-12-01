"""PostgreSQL-backed system configuration."""
from __future__ import annotations

import json

from core.l2_pg import connection, fetchall, fetchone


def get_raw(key: str, default=None):
    row = fetchone("SELECT value FROM system_config WHERE key=%s", (key,))
    return row[0] if row else default


def get(key: str, default=None):
    value = get_raw(key, None)
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def set(key: str, value, description: str | None = None) -> None:
    if isinstance(value, (list, dict)):
        encoded = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, bool):
        encoded = "true" if value else "false"
    else:
        encoded = str(value)
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO system_config(key,value,description,updated_at)
                VALUES(%s,%s,%s,now())
                ON CONFLICT(key) DO UPDATE SET
                  value=excluded.value,
                  description=COALESCE(
                    excluded.description,system_config.description
                  ),
                  updated_at=now()
                """,
                (key, encoded, description),
            )


def delete(key: str) -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM system_config WHERE key=%s", (key,))


def all(prefix: str | None = None) -> dict:
    if prefix:
        rows = fetchall(
            "SELECT key,value FROM system_config WHERE key LIKE %s",
            (f"{prefix}%",),
        )
    else:
        rows = fetchall("SELECT key,value FROM system_config")
    return {key: get(key) for key, _ in rows}
