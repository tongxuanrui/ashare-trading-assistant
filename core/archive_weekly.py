"""Legacy entry point for PostgreSQL L2 retention.

Raw L2 data has no SQLite archive path anymore.  This command delegates to the
single PostgreSQL retention implementation.
"""
from __future__ import annotations

from core.l2_data_cleanup import cleanup_l2_data


def archive_weekly(dry_run: bool = False) -> int:
    return cleanup_l2_data(dry_run=dry_run)


if __name__ == "__main__":
    import sys

    archive_weekly(dry_run="--dry" in sys.argv)
