# -*- coding: utf-8 -*-
"""Compatibility entry point for PG L2 order backfill."""
from core.ch_backfill_l2 import backfill_date


def run_sample_fix(date_str: str = "2026-05-13") -> int:
    return backfill_date(date_str)


if __name__ == "__main__":
    print("inserted", run_sample_fix())
