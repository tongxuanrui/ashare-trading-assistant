"""Build the completed-day market hierarchy as a PostgreSQL shadow read model."""
from __future__ import annotations

import argparse
import json

from core.market_hierarchy import build_hierarchy_snapshot, persist_snapshot


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    snapshot = build_hierarchy_snapshot()
    if not args.dry_run:
        persist_snapshot(snapshot)
    summary = {
        "trade_date": snapshot["trade_date"],
        "market": snapshot["market"],
        "sector_regimes": {
            key: sum(row["regime"] == key for row in snapshot["sectors"])
            for key in {row["regime"] for row in snapshot["sectors"]}
        },
        "stock_lanes": {
            key: sum(row["lane"] == key for row in snapshot["stocks"])
            for key in {row["lane"] for row in snapshot["stocks"]}
        },
        "persisted": not args.dry_run,
        "mode": "SHADOW",
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
