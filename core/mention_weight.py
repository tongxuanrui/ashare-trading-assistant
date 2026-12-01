"""PostgreSQL-backed stock mention weights."""
from __future__ import annotations

from datetime import datetime

from core.l2_pg import connection, fetchall


def init() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM stock_mention_log LIMIT 1")


def mention(code, name=None, boost=1.0):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO stock_mention_log(
                    code,name,weight,mention_count,last_mentioned,
                    first_mentioned
                )
                VALUES(%s,%s,%s,1,now(),now())
                ON CONFLICT(code) DO UPDATE SET
                  name=COALESCE(NULLIF(excluded.name,''),stock_mention_log.name),
                  weight=stock_mention_log.weight+excluded.weight,
                  mention_count=stock_mention_log.mention_count+1,
                  last_mentioned=now()
                """,
                (code, name or code, float(boost)),
            )


def get_weights():
    return {
        code: float(weight or 0)
        for code, weight in fetchall(
            "SELECT code,weight FROM stock_mention_log"
        )
    }


def boost_from_scanner_results(candidates):
    for code, *_ in candidates:
        mention(code, boost=0.5)


def sort_pool_by_weight():
    rows = fetchall(
        """
        SELECT w.code,w.name,
               COALESCE(m.weight,0) *
               POWER(
                 0.9,
                 GREATEST(
                   EXTRACT(DAY FROM now()-m.last_mentioned),0
                 )
               ) AS decayed_weight
        FROM watchlist w
        LEFT JOIN stock_mention_log m ON m.code=w.code
        WHERE w.is_active=true
        ORDER BY decayed_weight DESC NULLS LAST,w.code
        """
    )
    return [(code, name) for code, name, _ in rows]
