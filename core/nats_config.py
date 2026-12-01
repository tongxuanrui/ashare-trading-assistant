# -*- coding: utf-8 -*-
"""PostgreSQL-backed configuration for the production Level-2 NATS feed."""
from __future__ import annotations

from urllib.parse import urlparse

from core.l2_pg import connection, fetchall


class NATSConfigError(RuntimeError):
    """Raised when the production NATS configuration is missing or invalid."""


def ensure_schema() -> None:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS nats_runtime_config(
              key text PRIMARY KEY,
              value text NOT NULL,
              updated_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )


def get_all_nats_configs() -> dict[str, str]:
    ensure_schema()
    return {
        str(key): str(value)
        for key, value in fetchall("SELECT key,value FROM nats_runtime_config")
    }


def update_nats_config(key: str, value: str) -> None:
    ensure_schema()
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO nats_runtime_config(key,value,updated_at)
            VALUES(%s,%s,now())
            ON CONFLICT(key) DO UPDATE SET
              value=excluded.value,updated_at=excluded.updated_at
            """,
            (str(key), str(value)),
        )


def _normalise_server(value: str) -> str:
    server = value.strip()
    if not server:
        raise NATSConfigError("NATS server is empty")
    if "://" not in server:
        server = f"nats://{server}"
    parsed = urlparse(server)
    if parsed.scheme not in {"nats", "tls"} or not parsed.hostname:
        raise NATSConfigError(f"invalid NATS server: {server}")
    port = parsed.port or 4222
    return f"{parsed.scheme}://{parsed.hostname}:{port}"


def get_nats_connection_params() -> dict:
    configs = get_all_nats_configs()
    raw_servers = configs.get("servers") or configs.get("server") or ""
    servers = [
        _normalise_server(item)
        for item in raw_servers.replace(";", ",").split(",")
        if item.strip()
    ]
    username = (configs.get("username") or "").strip()
    password = configs.get("password") or ""
    if not servers:
        raise NATSConfigError("no NATS servers configured")
    if not username:
        raise NATSConfigError("NATS username is empty")
    if not password:
        raise NATSConfigError("NATS password is empty")
    kinds = tuple(
        item.strip().lower()
        for item in (configs.get("subscription_kinds") or "trans,order").split(",")
        if item.strip()
    )
    unsupported = sorted(set(kinds) - {"l2", "trans", "order"})
    if unsupported or not kinds:
        raise NATSConfigError(
            f"unsupported production NATS subscription kinds: {unsupported or kinds}"
        )
    max_subjects = int(configs.get("max_subjects") or 100)
    if max_subjects < len(kinds):
        raise NATSConfigError(
            f"max_subjects={max_subjects} cannot cover one stock with {len(kinds)} kinds"
        )
    return {
        "servers": servers,
        "username": username,
        "password": password,
        "name": (configs.get("client_name") or "openclaw-l2-primary").strip(),
        "subscription_kinds": kinds,
        "max_subjects": max_subjects,
        "connect_timeout": float(configs.get("connect_timeout") or 5),
        "reconnect_time_wait": float(configs.get("reconnect_time_wait") or 2),
        "ping_interval": int(configs.get("ping_interval") or 20),
        "max_outstanding_pings": int(configs.get("max_outstanding_pings") or 3),
    }
