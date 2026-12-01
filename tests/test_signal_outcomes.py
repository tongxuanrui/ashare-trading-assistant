import json
import sqlite3

import pandas as pd

from core.outcome_backfill import compute_outcome
from core.signal_event_store import connect, record_snapshot_events


def test_signal_events_are_deduplicated(tmp_path):
    path = str(tmp_path / "x.db")
    kwargs = dict(
        completed_at="2026-07-14T15:03:00+08:00", pool_version="p1",
        engine_name="v5.2", engine_sha256="abc", quality={"quality_passed": True},
        results=[{"code": "600001.SH", "name": "A", "score": 90, "close": 10}],
        phase="closing", db_path=path,
    )
    first = record_snapshot_events(**kwargs)
    second = record_snapshot_events(**kwargs)
    assert first["event_count"] == 3
    assert second["event_count"] == 0
    with connect(path) as db:
        assert db.execute("SELECT count(*) FROM signal_events").fetchone()[0] == 3


def test_outcome_math_keeps_model_and_cost_return_separate():
    signal = {"trade_date": "2026-07-14", "raw_result_json": json.dumps({"close": 10})}
    frame = pd.DataFrame([
        {"trade_date": "20260715", "open": 10.1, "close": 10.2, "high": 10.4, "low": 9.9, "pre_close": 10, "amount": 100},
        {"trade_date": "20260716", "open": 10.2, "close": 10.3, "high": 10.5, "low": 10.0, "pre_close": 10.2, "amount": 100},
        {"trade_date": "20260717", "open": 10.3, "close": 10.4, "high": 10.6, "low": 10.1, "pre_close": 10.3, "amount": 100},
        {"trade_date": "20260720", "open": 10.4, "close": 10.5, "high": 10.7, "low": 10.2, "pre_close": 10.4, "amount": 100},
        {"trade_date": "20260721", "open": 10.5, "close": 10.6, "high": 10.8, "low": 10.3, "pre_close": 10.5, "amount": 100},
    ])
    result = compute_outcome(signal, frame)
    assert round(result["return_close_close_1d"], 3) == 2.0
    assert round(result["return_3d"], 3) == 4.0
    assert round(result["return_5d"], 3) == 6.0
    assert result["net_return"] < result["return_close_close_1d"]

