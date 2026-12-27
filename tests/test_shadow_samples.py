from contextlib import closing
from datetime import date
from unittest.mock import Mock

import pandas as pd
import pytest

from core.outcome_backfill import backfill_due, compute_outcome
from core.shadow_research import build_shadow_report
from core.signal_event_store import connect, record_snapshot_events


SIGNAL = {"trade_date": "2026-01-05", "code": "600001", "raw_result_json": '{"close":10}'}


def prices(opening=10.1, close=10.2):
    return pd.DataFrame([{
        "trade_date": "20260106", "open": opening, "close": close,
        "high": 11, "low": 9, "pre_close": 10, "amount": 100,
    }])


def test_opening_gap_is_not_counted_and_zero_after_costs_is_exact():
    result = compute_outcome(SIGNAL, prices(10.5))
    assert result["return_close_close_1d"] == pytest.approx(2)
    assert result["net_return"] == pytest.approx((10.2 / 10.5 - 1) * 100 - 0.18)
    assert result["net_return"] < 0
    assert compute_outcome(SIGNAL, prices(10, 10.018))["net_return"] == 0
    assert compute_outcome(SIGNAL, prices(10, 10.1), estimated_fees_bps=0,
                           estimated_slippage_bps=5)["net_return"] == pytest.approx(0.95)


@pytest.mark.parametrize("opening,eligible", [(9.05, 0), (9.051, 1), (10.949, 1), (10.95, 0)])
def test_exact_opening_boundaries(opening, eligible):
    result = compute_outcome(SIGNAL, prices(opening))
    assert result["tradable_at_open"] == eligible
    assert (result["net_return"] is not None) == bool(eligible)


def test_replay_rejects_mixed_stocks_even_when_dates_do_not_overlap():
    bars = pd.concat([prices(), prices().assign(trade_date="20260107")], ignore_index=True)
    bars["ts_code"] = ["600001.SH", "600001.XSHG"]
    assert compute_outcome(SIGNAL, bars)["status"] == "partial"
    with pytest.raises(ValueError, match="stock code"):
        compute_outcome(SIGNAL, bars.assign(code="600002"))
    with pytest.raises(ValueError, match="stock code"):
        compute_outcome(SIGNAL, bars.assign(ts_code="600002.SH"))
    with pytest.raises(ValueError, match="stock code"):
        compute_outcome({"trade_date": SIGNAL["trade_date"], "raw_result_json": '{"close":10}'},
                        bars.assign(ts_code=["600001.SH", "600002.SH"]))


@pytest.fixture
def pending_ledger(tmp_path):
    db = str(tmp_path / "signals.db")
    snapshot = record_snapshot_events(
        completed_at="2026-01-05T15:03:00+08:00", pool_version="p1",
        engine_name="sample", engine_sha256="abc", quality={"quality_passed": True},
        results=[{"code": "600001.SH", "score": 90, "close": 10}],
        phase="closing", db_path=db,
    )
    assert snapshot["event_count"] == 3
    return db


@pytest.fixture
def ledger(pending_ledger):
    db = pending_ledger
    stats = backfill_due(db, as_of=date(2026, 1, 6), fetch_daily=lambda *_: prices())
    assert stats["updated"] == 3
    return db


def test_one_daily_fetch_per_stock_and_signal_date(pending_ledger, tmp_path):
    fetch = Mock(side_effect=[prices().assign(amount=0), prices()])
    stats = backfill_due(pending_ledger, as_of=date(2026, 1, 6), fetch_daily=fetch)
    fetch.assert_called_once_with("600001", "20260106", "20260106")
    assert stats["updated"] == 3
    report = build_shadow_report(pending_ledger, tmp_path / "metrics.json")
    assert report["groups"]["all"]["samples"] == 0
    assert report["invalid_or_conflicting_stock_days"] == 0


def test_failed_provider_is_shared_and_retried_on_next_run(pending_ledger):
    fetch = Mock(side_effect=[RuntimeError("offline"), prices()])
    stats = backfill_due(pending_ledger, as_of=date(2026, 1, 6), fetch_daily=fetch)
    assert stats["failed"] == 3 and fetch.call_count == 1
    stats = backfill_due(pending_ledger, as_of=date(2026, 1, 6), fetch_daily=fetch)
    assert stats["updated"] == 3 and fetch.call_count == 2
    with closing(connect(pending_ledger)) as db:
        assert not db.execute("SELECT * FROM signal_outcomes WHERE error IS NOT NULL").fetchall()


@pytest.mark.parametrize("first", ["failed", "pending", "partial"])
def test_small_batches_reach_unattempted_tags_before_retrying(pending_ledger, first):
    initial = {"failed": RuntimeError("offline"), "pending": prices().assign(trade_date="20260107"),
               "partial": prices()}[first]
    fetch = Mock(side_effect=[initial, prices(), prices()])
    for _ in range(3):
        stats = backfill_due(pending_ledger, as_of=date(2026, 1, 6), limit=1, fetch_daily=fetch)
        assert stats["examined"] == 1
    with closing(connect(pending_ledger)) as db:
        statuses = db.execute("SELECT status, filled_at FROM signal_outcomes").fetchall()
    assert all(row["filled_at"] for row in statuses)
    assert sum(row["status"] == "partial" for row in statuses) == (3 if first == "partial" else 2)


@pytest.mark.parametrize("quality", ["false", "0", False, None, 0, 2])
def test_failed_quality_never_creates_events(tmp_path, quality):
    snapshot = record_snapshot_events(
        completed_at="2026-01-05T15:03:00+08:00", pool_version="p1",
        engine_name="sample", engine_sha256="abc", quality={"quality_passed": quality},
        results=[{"code": "600001.SH", "score": 90, "close": 10}],
        phase="closing", db_path=str(tmp_path / "signals.db"),
    )
    assert snapshot["snapshot_recorded"] is False


def test_signal_day_uses_exchange_clock_before_deduplication(tmp_path):
    args = dict(pool_version="p1", engine_name="sample", engine_sha256="abc",
                quality={"quality_passed": True}, results=[{"code": "600001.SH", "close": 10}],
                phase="closing", db_path=str(tmp_path / "signals.db"))
    assert record_snapshot_events(completed_at="2026-01-04T23:30:00Z", **args)["event_count"] == 2
    assert record_snapshot_events(completed_at="2026-01-05T07:30:00+08:00", **args)["event_count"] == 0
    with closing(connect(args["db_path"])) as db:
        assert {r["trade_date"] for r in db.execute("SELECT * FROM signal_events")} == {"2026-01-05"}


def test_legacy_metrics_recomputed_once_per_group_without_rewriting_ledger(ledger, tmp_path):
    with closing(connect(ledger)) as db:
        db.execute("UPDATE signal_outcomes SET net_return=1.82")
        db.commit()
    report = build_shadow_report(ledger, tmp_path / "report.json", min_samples=3)
    assert report["sample_unit"] == "stock_per_signal_date"
    for group in report["groups"].values():
        assert group["samples"] == 1
        assert group["mean_net_return"] == 0.8101
        assert not group["eligible_for_review"]
    with closing(connect(ledger)) as db:
        assert db.execute("SELECT COUNT(*) FROM signal_outcomes WHERE net_return=1.82").fetchone()[0] == 3


@pytest.mark.parametrize("assignment", [
    "next_close=10.5", "estimated_fees=NULL", "estimated_fees=-1", "tradable_at_open=0",
])
def test_conflicting_or_unusable_evidence_is_not_counted(ledger, tmp_path, assignment):
    with closing(connect(ledger)) as db:
        db.execute(f"UPDATE signal_outcomes SET {assignment} WHERE signal_id IN "
                   "(SELECT signal_id FROM signal_events WHERE event_type='closing')")
        db.commit()
    report = build_shadow_report(ledger, tmp_path / "report.json")
    assert report["invalid_or_conflicting_stock_days"] == 1
    assert all(g["samples"] == 0 for g in report["groups"].values())


def test_partial_outcomes_with_errors_are_excluded(ledger, tmp_path):
    with closing(connect(ledger)) as db:
        db.execute("UPDATE signal_outcomes SET error='incomplete feed'")
        db.commit()
    report = build_shadow_report(ledger, tmp_path / "report.json")
    assert report["groups"]["all"]["samples"] == 0


def test_empty_refresh_cannot_restore_stale_samples(ledger, tmp_path):
    fetch = Mock(side_effect=[RuntimeError("offline"), prices().assign(trade_date="20260107"), prices()])
    for status in ["failed", "pending", "updated"]:
        stats = backfill_due(ledger, as_of=date(2026, 1, 6), fetch_daily=fetch)
        assert stats[status] == 3
        report = build_shadow_report(ledger, tmp_path / "report.json")
        assert report["groups"]["all"]["samples"] == int(status == "updated")


@pytest.mark.parametrize("limit", [-1, 0, 1.5, True])
def test_bad_limit_cannot_trigger_unbounded_fetch(pending_ledger, limit):
    fetch = Mock()
    with pytest.raises(ValueError, match="limit"):
        backfill_due(pending_ledger, as_of=date(2026, 1, 6), fetch_daily=fetch, limit=limit)
    fetch.assert_not_called()


def test_report_cannot_overwrite_its_own_ledger(ledger):
    with pytest.raises(ValueError, match="output"):
        build_shadow_report(ledger, ledger)
    with closing(connect(ledger)) as db:
        assert db.execute("SELECT count(*) FROM signal_events").fetchone()[0] == 3
