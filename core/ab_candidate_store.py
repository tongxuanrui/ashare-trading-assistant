# -*- coding: utf-8 -*-
"""PostgreSQL ledger joining the completed daily AB scan to intraday checks."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Mapping, Sequence

from core.l2_pg import connection, fetchall_dict, fetchone_dict

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "sql" / "create_ab_candidate_ledger_pg.sql"


def ensure_schema() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA.read_text(encoding="utf-8"))


def publish_candidates(signal_date: date | str, candidates: Sequence[Mapping], *,
                       universe_count: int, detail: Mapping | None = None) -> None:
    """Atomically replace one completed signal day's authoritative AB list."""
    ensure_schema()
    with connection() as conn:
        conn.autocommit = False
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO ab_candidate_runs
                       (signal_date,status,universe,universe_count,candidate_count,detail)
                       VALUES (%s,'COMPLETE','pool_locked_codes',%s,%s,%s::jsonb)
                       ON CONFLICT (signal_date) DO UPDATE SET
                         status=EXCLUDED.status,universe=EXCLUDED.universe,
                         universe_count=EXCLUDED.universe_count,
                         candidate_count=EXCLUDED.candidate_count,
                         completed_at=now(),detail=EXCLUDED.detail""",
                    (signal_date, int(universe_count), len(candidates),
                     json.dumps(dict(detail or {}), ensure_ascii=False)),
                )
                cur.execute("DELETE FROM ab_daily_candidates WHERE signal_date=%s", (signal_date,))
                for item in candidates:
                    cur.execute(
                        """INSERT INTO ab_daily_candidates
                           (signal_date,code,name,score,ranking_score,evidence)
                           VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
                        (signal_date, item["code"], item.get("name") or "",
                         float(item["score"]), float(item["ranking_score"]),
                         json.dumps(dict(item), ensure_ascii=False, default=str)),
                    )
                # Capture the unchanged formal publication in the same transaction.
                # Ledger failures are explicit and roll back both sides together.
                from core.ab_outcome_store import record_publication
                record_publication(
                    cur, signal_date, candidates, universe_count=universe_count,
                    detail=detail,
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True


def load_run(signal_date: date | str) -> dict | None:
    ensure_schema()
    return fetchone_dict(
        "SELECT * FROM ab_candidate_runs WHERE signal_date=%s AND status='COMPLETE'",
        (signal_date,),
    )


def load_candidates(signal_date: date | str) -> list[dict]:
    ensure_schema()
    return fetchall_dict(
        """SELECT signal_date,code,name,score,ranking_score,evidence
           FROM ab_daily_candidates WHERE signal_date=%s
           ORDER BY ranking_score DESC,code""", (signal_date,),
    )
