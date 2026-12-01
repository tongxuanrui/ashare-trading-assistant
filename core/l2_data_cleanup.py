# -*- coding: utf-8 -*-
"""Retention cleanup for the PostgreSQL/TimescaleDB L2 store."""
from __future__ import annotations

import datetime
from pathlib import Path

from core.l2_pg import connection

KEEP_DAYS = 30
LOG_FILE = Path("./logs/l2_cleanup.log")
ALLOWED_TABLES = ("l2_trans", "l2_order")


def log(message: str) -> None:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{now}] {message}"
    print(line)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def cleanup_l2_data(dry_run: bool = False) -> int:
    """Delete L2 rows older than the retention window in one PG transaction."""
    cutoff = datetime.date.today() - datetime.timedelta(days=KEEP_DAYS)
    log(f"=== PostgreSQL L2 cleanup {'DRY RUN' if dry_run else 'RUN'} ===")
    log(f"retention={KEEP_DAYS} days cutoff={cutoff.isoformat()}")
    total_deleted = 0

    with connection() as conn:
        previous_autocommit = conn.autocommit
        conn.autocommit = False
        try:
            with conn.cursor() as cur:
                for table in ALLOWED_TABLES:
                    cur.execute(
                        f"SELECT count(*) FROM {table} WHERE trade_date < %s",
                        (cutoff,),
                    )
                    old_count = int(cur.fetchone()[0])
                    cur.execute(
                        f"SELECT count(*) FROM {table} WHERE trade_date >= %s",
                        (cutoff,),
                    )
                    keep_count = int(cur.fetchone()[0])
                    log(
                        f"{table}: expired={old_count:,} retained={keep_count:,}"
                    )
                    if old_count == 0 or dry_run:
                        continue
                    if keep_count == 0:
                        raise RuntimeError(
                            f"refusing to delete all rows from {table}"
                        )
                    cur.execute(
                        f"DELETE FROM {table} WHERE trade_date < %s",
                        (cutoff,),
                    )
                    if cur.rowcount != old_count:
                        raise RuntimeError(
                            f"{table} delete verification mismatch: "
                            f"{cur.rowcount}/{old_count}"
                        )
                    total_deleted += cur.rowcount
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = previous_autocommit

    log(f"cleanup complete: deleted={total_deleted:,}")
    return total_deleted


if __name__ == "__main__":
    import sys

    cleanup_l2_data(dry_run="--dry" in sys.argv)
