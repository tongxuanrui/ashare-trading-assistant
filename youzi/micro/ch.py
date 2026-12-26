# -*- coding: utf-8 -*-
"""ClickHouse 只读客户端 —— youzi 专用，限时限量，绝不写远端。"""
import os

_client = None


def _connection_options():
    # Keep host, user and password in one namespace, including on mixed installs.
    legacy = bool(os.getenv("CH_PASSWORD"))
    prefix = "CH_" if legacy else "CLICKHOUSE_"
    password = os.getenv(prefix + "PASSWORD") or os.getenv("CLICKHOUSE_PWD")
    user = os.getenv(prefix + "USER")
    if not user or not password:
        raise RuntimeError(f"Configure {prefix}USER and {prefix}PASSWORD for the read-only radar")
    return {
        "host": os.getenv(prefix + "HOST", "localhost"),
        "port": int(os.getenv("CH_PORT" if legacy else "CLICKHOUSE_NATIVE_PORT", "9000")),
        "user": user,
        "password": password,
        "database": os.getenv(prefix + "DB", "share"),
    }


def client():
    global _client
    if _client is None:
        options = _connection_options()
        from clickhouse_driver import Client

        _client = Client(
            **options, connect_timeout=10,
            settings={"max_execution_time": 120, "readonly": 1},
        )
    return _client


def query(sql: str, params: dict = None):
    """带一次自动重连的查询。"""
    global _client
    active = client()
    try:
        return active.execute(sql, params or {})
    except Exception:
        try:
            if _client is not None:
                _client.disconnect()
        except Exception:
            pass
        _client = None
        return client().execute(sql, params or {})
