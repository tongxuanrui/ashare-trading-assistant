# -*- coding: utf-8 -*-
"""ClickHouse 只读客户端 —— youzi 专用，限时限量，绝不写远端。"""
import os
from clickhouse_driver import Client

CH_HOST = os.getenv('CH_HOST', 'localhost')
CH_PORT = int(os.getenv('CH_PORT', '9000'))
CH_USER = os.getenv('CH_USER', 'hisdata127')
CH_PASS = os.getenv('CH_PASSWORD', 'his@74Rv')
CH_DB = os.getenv('CH_DB', 'share')

_client = None


def client() -> Client:
    global _client
    if _client is None:
        _client = Client(
            host=CH_HOST, port=CH_PORT, user=CH_USER, password=CH_PASS,
            database=CH_DB, connect_timeout=10,
            settings={'max_execution_time': 120, 'readonly': 1})
    return _client


def query(sql: str, params: dict = None):
    """带一次自动重连的查询。"""
    global _client
    try:
        return client().execute(sql, params or {})
    except Exception:
        try:
            if _client is not None:
                _client.disconnect()
        except Exception:
            pass
        _client = None
        return client().execute(sql, params or {})
