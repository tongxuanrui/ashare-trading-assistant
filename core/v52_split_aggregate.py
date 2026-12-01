# -*- coding: utf-8 -*-
"""Compatibility facade for PG-backed split-order detection."""
from __future__ import annotations


def detect_many(codes, date, db_path=None, aggregate_path=None):
    # SQLite aggregate caches were retired. TimescaleDB is the only L2 source.
    from core.v52_realtime_snapshot import batch_split_detection

    return batch_split_detection(codes, date)
