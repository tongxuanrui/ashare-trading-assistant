# -*- coding: utf-8 -*-
"""Small pooled access layer for the local PostgreSQL/TimescaleDB L2 store."""
from contextlib import contextmanager
import re
from collections.abc import Mapping
import threading

from core.local_secrets import get_l2_pg_dsn

_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                from psycopg2.pool import ThreadedConnectionPool

                _pool = ThreadedConnectionPool(
                    1,
                    12,
                    dsn=get_l2_pg_dsn(required=True),
                    connect_timeout=10,
                    application_name="openclaw_l2_query",
                )
    return _pool


@contextmanager
def connection():
    pool = _get_pool()
    conn = pool.getconn()
    try:
        conn.autocommit = True
        yield conn
    finally:
        pool.putconn(conn)


def fetchone(query, params=()):
    with connection() as conn:
        cur = conn.cursor()
        cur.execute(query, params)
        return cur.fetchone()


def fetchall(query, params=()):
    with connection() as conn:
        cur = conn.cursor()
        cur.execute(query, params)
        return cur.fetchall()


def fetchall_dict(query, params=()):
    from psycopg2.extras import RealDictCursor

    with connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(query, params)
        return [dict(row) for row in cur.fetchall()]


def fetchone_dict(query, params=()):
    from psycopg2.extras import RealDictCursor

    with connection() as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(query, params)
        row = cur.fetchone()
        return dict(row) if row else None


class CompatRow:
    """Tuple-like row that also supports SQLite-style string indexing."""

    def __init__(self, values, columns):
        self._values = tuple(values)
        self._mapping = dict(zip(columns, values))

    def __getitem__(self, key):
        return self._mapping[key] if isinstance(key, str) else self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return self._mapping.keys()

    def items(self):
        return self._mapping.items()

    def get(self, key, default=None):
        return self._mapping.get(key, default)


def _compat_sql(sql: str) -> str:
    """Translate the small SQLite read-query subset used by legacy L2 code."""
    sql = re.sub(r"\bcount\(\)", "count(*)", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bIFNULL\(", "COALESCE(", sql, flags=re.IGNORECASE)
    sql = re.sub(r"date\(\s*'now'\s*\)", "CURRENT_DATE", sql, flags=re.IGNORECASE)
    sql = re.sub(
        r"date\(\s*'now'\s*,\s*'-1 day'\s*\)",
        "(CURRENT_DATE - INTERVAL '1 day')::date",
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(
        r"datetime\(\s*'now'\s*,\s*'-([0-9]+) (minute|hour)s?'\s*\)",
        lambda match: f"(now() - INTERVAL '{match.group(1)} {match.group(2)}')",
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(r"\[([A-Za-z_][A-Za-z0-9_]*)\]", r'"\1"', sql)
    sql = re.sub(
        r"^\s*BEGIN\s+IMMEDIATE\s*$", "BEGIN", sql, flags=re.IGNORECASE
    )
    sql = re.sub(
        r":([A-Za-z_][A-Za-z0-9_]*)", r"%(\1)s", sql
    )
    return sql.replace("?", "%s")


def _compat_params(sql: str, params):
    if isinstance(params, Mapping):
        return dict(params)
    lower_sql = sql.lower()
    normalized = []
    for value in params or ():
        raw = str(value)
        if "trade_date" in lower_sql and isinstance(value, int) and len(raw) == 8:
            value = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
        elif (
            ("trade_time" in lower_sql or "order_time" in lower_sql)
            and isinstance(value, int)
            and len(raw) >= 6
        ):
            value = raw
        normalized.append(value)
    return tuple(normalized)


class CompatCursor:
    """Minimal SQLite-shaped cursor backed by a PostgreSQL connection."""

    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def execute(self, sql, params=()):
        translated = _compat_sql(sql)
        self._cursor.execute(translated, _compat_params(sql, params))
        return self

    def executemany(self, sql, params):
        translated = _compat_sql(sql)
        self._cursor.executemany(
            translated, [_compat_params(sql, row) for row in params]
        )
        return self

    def _columns(self):
        return [item.name for item in (self._cursor.description or ())]

    def fetchone(self):
        row = self._cursor.fetchone()
        return None if row is None else CompatRow(row, self._columns())

    def fetchall(self):
        columns = self._columns()
        return [CompatRow(row, columns) for row in self._cursor.fetchall()]

    def close(self):
        self._cursor.close()

    def __iter__(self):
        columns = self._columns()
        for row in self._cursor:
            yield CompatRow(row, columns)


class CompatConnection:
    """Dedicated PG connection for incremental migration of legacy L2 modules."""

    def __init__(self):
        self._pool = _get_pool()
        self._conn = self._pool.getconn()
        self._conn.autocommit = True
        self.row_factory = None

    def cursor(self):
        return CompatCursor(self._conn.cursor())

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def executemany(self, sql, params):
        return self.cursor().executemany(sql, params)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        if self._conn is not None:
            self._pool.putconn(self._conn)
            self._conn = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


def connect_compat(*_args, **_kwargs):
    """Return a PostgreSQL connection with the legacy L2 DB-API surface."""
    return CompatConnection()
