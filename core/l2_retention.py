"""PostgreSQL-only L2 retention planning and audit."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from core.l2_pg import connection, fetchall_dict


def _ensure_schema() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS l2_retention_audit(
                    id BIGSERIAL PRIMARY KEY,
                    trade_date DATE NOT NULL,
                    action TEXT NOT NULL,
                    dry_run BOOLEAN NOT NULL,
                    details TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )


def cleanup_candidates(keep_days: int = 30) -> list[dict]:
    cutoff = date.today() - timedelta(days=max(1, keep_days))
    return fetchall_dict(
        """
        SELECT trade_date,
               COUNT(*) FILTER (WHERE source='trans') AS trans_count,
               COUNT(*) FILTER (WHERE source='order') AS order_count
        FROM (
            SELECT trade_date,'trans'::text AS source FROM l2_trans
            WHERE trade_date < %s
            UNION ALL
            SELECT trade_date,'order'::text AS source FROM l2_order
            WHERE trade_date < %s
        ) old_rows
        GROUP BY trade_date
        ORDER BY trade_date
        """,
        (cutoff, cutoff),
    )


def plan_retention(keep_days: int = 30) -> dict:
    _ensure_schema()
    candidates = cleanup_candidates(keep_days)
    return {
        "dry_run": True,
        "source": "postgresql",
        "candidate_count": len(candidates),
        "candidates": [str(item["trade_date"]) for item in candidates],
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
