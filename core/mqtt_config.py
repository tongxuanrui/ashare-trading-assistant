# -*- coding: utf-8 -*-
"""PostgreSQL-backed MQTT runtime configuration and subscription pool."""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from core.local_secrets import get_l2_pg_dsn

EXPECTED_STOCK_COUNT = 100
_CODE_RE = re.compile(r"^\d{6}$")
_db_lock = threading.RLock()
_connection = None


class MQTTConfigError(RuntimeError):
    """Raised when production MQTT configuration is unavailable or invalid."""


@dataclass(frozen=True)
class SubscriptionSnapshot:
    stocks: tuple[str, ...]
    revision: str
    source: str
    updated_at: str


def _get_connection():
    """Return one autocommit PG connection shared behind ``_db_lock``."""
    global _connection
    if _connection is None or _connection.closed:
        import psycopg2

        _connection = psycopg2.connect(
            get_l2_pg_dsn(required=True),
            connect_timeout=10,
            application_name="openclaw_l2_mqtt_config",
        )
        _connection.autocommit = True
    return _connection


def _execute(query: str, params=(), *, fetchall: bool = False):
    global _connection
    with _db_lock:
        for attempt in range(2):
            try:
                cur = _get_connection().cursor()
                cur.execute(query, params)
                return cur.fetchall() if fetchall else cur.fetchone()
            except Exception:
                if _connection is not None:
                    try:
                        _connection.close()
                    except Exception:
                        pass
                _connection = None
                if attempt:
                    raise


def _normalize_code(value: object) -> Optional[str]:
    code = str(value or "").strip().upper().split(".", 1)[0]
    return code if _CODE_RE.fullmatch(code) else None


def get_mqtt_config(key: str, default: str = "") -> str:
    row = _execute(
        "SELECT value FROM mqtt_runtime_config WHERE key=%s", (key,)
    )
    return str(row[0]) if row else default


def get_all_mqtt_configs() -> dict:
    rows = _execute(
        "SELECT key,value FROM mqtt_runtime_config", fetchall=True
    )
    return {key: value for key, value in rows}


def update_mqtt_config(key: str, value: str) -> bool:
    try:
        _execute(
            """
            INSERT INTO mqtt_runtime_config(key,value,updated_at)
            VALUES(%s,%s,now())
            ON CONFLICT(key) DO UPDATE SET
                value=excluded.value,
                updated_at=excluded.updated_at
            RETURNING key
            """,
            (key, str(value)),
        )
        return True
    except Exception:
        return False


def get_subscription_snapshot(
    expected_count: int = EXPECTED_STOCK_COUNT,
) -> SubscriptionSnapshot:
    rows = _execute(
        """
        SELECT position,code,revision,updated_at
        FROM mqtt_subscription_pool
        ORDER BY position
        """,
        fetchall=True,
    )
    codes = [_normalize_code(row[1]) for row in rows]
    positions = [row[0] for row in rows]
    revisions = {row[2] for row in rows}
    if (
        len(rows) != expected_count
        or positions != list(range(1, expected_count + 1))
        or any(code is None for code in codes)
        or len(set(codes)) != expected_count
        or len(revisions) != 1
    ):
        raise MQTTConfigError(
            "PG mqtt_subscription_pool must contain exactly 100 ordered, "
            f"unique codes under one revision; rows={len(rows)} "
            f"revisions={len(revisions)}"
        )
    revision = next(iter(revisions))
    digest = hashlib.sha256(",".join(codes).encode("ascii")).hexdigest()[:16]
    # The publisher revision is retained for audit; the content digest makes
    # accidental same-version content changes visible to the running service.
    effective_revision = f"{revision}:{digest}"
    updated_at = max(row[3] for row in rows)
    return SubscriptionSnapshot(
        tuple(codes),
        effective_revision,
        "postgresql.mqtt_subscription_pool",
        updated_at.isoformat(timespec="seconds"),
    )


def get_default_stocks() -> List[str]:
    return list(get_subscription_snapshot().stocks)


def publish_subscription_pool(codes, revision: str) -> SubscriptionSnapshot:
    """Atomically replace the authoritative ordered 100-stock PG pool."""
    normalized = [_normalize_code(code) for code in codes]
    if (
        len(normalized) != EXPECTED_STOCK_COUNT
        or any(code is None for code in normalized)
        or len(set(normalized)) != EXPECTED_STOCK_COUNT
    ):
        raise MQTTConfigError("publication requires exactly 100 unique stock codes")
    global _connection
    with _db_lock:
        conn = _get_connection()
        previous = conn.autocommit
        conn.autocommit = False
        try:
            cur = conn.cursor()
            cur.execute("LOCK TABLE mqtt_subscription_pool IN EXCLUSIVE MODE")
            cur.execute(
                """
                WITH next_id AS (
                    SELECT nextval(
                        'mqtt_subscription_snapshot_id_seq'
                    ) AS snapshot_id
                )
                INSERT INTO mqtt_subscription_pool_history(
                    snapshot_id,revision,position,code,captured_at
                )
                SELECT next_id.snapshot_id,pool.revision,pool.position,
                       pool.code,now()
                FROM mqtt_subscription_pool AS pool
                CROSS JOIN next_id
                WHERE (SELECT count(*) FROM mqtt_subscription_pool)=100
                """
            )
            cur.execute("DELETE FROM mqtt_subscription_pool")
            cur.executemany(
                """
                INSERT INTO mqtt_subscription_pool(position,code,revision,updated_at)
                VALUES(%s,%s,%s,now())
                """,
                [
                    (position, code, str(revision))
                    for position, code in enumerate(normalized, 1)
                ],
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = previous
    return get_subscription_snapshot()


def restore_previous_subscription_pool() -> SubscriptionSnapshot:
    """Restore the latest complete prior pool from PostgreSQL history."""
    rows = _execute(
        """
        SELECT position,code,revision
        FROM mqtt_subscription_pool_history
        WHERE snapshot_id=(
            SELECT snapshot_id
            FROM mqtt_subscription_pool_history
            GROUP BY snapshot_id
            HAVING count(*)=100
            ORDER BY max(captured_at) DESC,snapshot_id DESC
            LIMIT 1
        )
        ORDER BY position
        """,
        fetchall=True,
    )
    if len(rows) != EXPECTED_STOCK_COUNT:
        raise MQTTConfigError("no complete PostgreSQL subscription backup exists")
    return publish_subscription_pool(
        [row[1] for row in rows],
        f"restore-{rows[0][2]}-{datetime.now().strftime('%Y%m%d%H%M%S')}",
    )


def get_mqtt_connection_params() -> dict:
    configs = get_all_mqtt_configs()
    host = str(configs.get("host") or "").strip()
    username = str(configs.get("username") or "").strip()
    password = str(configs.get("password") or "")
    client_id = str(configs.get("client_id") or username).strip()
    port = int(configs.get("port") or 1883)
    keepalive = int(configs.get("keepalive") or 60)
    qos = int(configs.get("qos") or 0)
    if not host:
        raise MQTTConfigError("mqtt host is empty")
    if not username:
        raise MQTTConfigError("mqtt username is empty")
    if not password:
        raise MQTTConfigError("mqtt password is empty")
    if not client_id:
        raise MQTTConfigError("mqtt client_id is empty")
    if not 1 <= port <= 65535:
        raise MQTTConfigError(f"invalid mqtt port: {port}")
    if not 20 <= keepalive <= 300:
        raise MQTTConfigError(f"mqtt keepalive must be 20..300: {keepalive}")
    if qos not in (0, 1):
        raise MQTTConfigError(f"unsupported mqtt qos: {qos}")
    return {
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "keepalive": keepalive,
        "qos": qos,
        "client_id": client_id,
    }


class MQTTConfig:
    @property
    def host(self) -> str:
        return get_mqtt_connection_params()["host"]

    @property
    def port(self) -> int:
        return get_mqtt_connection_params()["port"]

    @property
    def username(self) -> str:
        return get_mqtt_connection_params()["username"]

    @property
    def password(self) -> str:
        return get_mqtt_connection_params()["password"]

    @property
    def client_id(self) -> str:
        return get_mqtt_connection_params()["client_id"]

    @property
    def status(self) -> str:
        return get_mqtt_config("status", "disconnected")

    @property
    def qos(self) -> int:
        return get_mqtt_connection_params()["qos"]

    @property
    def keepalive(self) -> int:
        return get_mqtt_connection_params()["keepalive"]

    def update_status(self, status: str, error: Optional[str] = None) -> None:
        update_mqtt_config("status", status)
        if error:
            update_mqtt_config("last_error", error)
        if status == "connected":
            update_mqtt_config(
                "last_connected", datetime.now().isoformat(timespec="seconds")
            )


mqtt_config = MQTTConfig()


if __name__ == "__main__":
    snapshot = get_subscription_snapshot()
    params = get_mqtt_connection_params()
    print(
        f"MQTT {params['host']}:{params['port']} user={params['username']} "
        f"pool={len(snapshot.stocks)} revision={snapshot.revision}"
    )
