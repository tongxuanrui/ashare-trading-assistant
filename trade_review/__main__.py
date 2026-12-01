"""Command-line interface for a local, offline review."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path

from .review import build_report


def json_value(value: Decimal | datetime) -> str:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"Unsupported report value: {type(value).__name__}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Review explicitly linked signals and broker CSV receipts.")
    parser.add_argument("--signals", required=True, type=Path, help="Historical signal CSV")
    parser.add_argument("--receipts", required=True, type=Path, help="Single-account broker receipt CSV")
    args = parser.parse_args()
    try:
        report = build_report(args.signals, args.receipts)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"trade_review: {exc}\n")
    print(json.dumps(report, ensure_ascii=True, indent=2, default=json_value))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
