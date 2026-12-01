# -*- coding: utf-8 -*-
"""Explicit AB observation maintenance; never scans, sends, or submits orders."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import ab_outcome_store


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--install-schema", action="store_true")
    action.add_argument("--sync-historical", action="store_true")
    action.add_argument("--backfill", action="store_true")
    action.add_argument("--status", action="store_true")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args(argv)
    try:
        if args.status:
            result = ab_outcome_store.status_report()
        elif args.install_schema:
            result = ab_outcome_store.install_schema()
        elif args.sync_historical:
            result = ab_outcome_store.sync_historical()
        else:
            from core.job_health import atomic_json
            result = ab_outcome_store.backfill(limit=args.limit)
            atomic_json(ROOT / "data" / "job_health" / "ab_candidate_outcomes.json", result)
        print(json.dumps(result, ensure_ascii=False, default=str, indent=2))
        return 2 if result.get("status") in ("BLOCKED", "NO_INPUT", "NOT_INSTALLED") else 0
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
