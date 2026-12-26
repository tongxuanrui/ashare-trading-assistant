"""Offline examples for the same-stock, same-version review."""

from datetime import date, timedelta

import pytest

from ashare_assistant.signal_review import review_signals


STOCK = {"code": "000000", "version": "demo-v1", "date": "2026-01-08"}


def signal(index=0, close=101, **overrides):
    day = date(2025, 6, 9) + timedelta(weeks=index)
    return {
        "code": STOCK["code"], "version": STOCK["version"],
        "signal_date": day.isoformat(), "known_on": (day + timedelta(days=3)).isoformat(),
        "next_open": 100, "third_close": close, "period_low": 90, **overrides,
    }


def review(*rows):
    return review_signals({**STOCK, "previous_signals": list(rows)})


def test_absent_or_empty_history_cannot_trigger_review():
    assert review_signals(STOCK) == review() == {
        "status": "empty", "reasons": [], "total": 0, "other": 0, "pending": 0,
        "streak": 0, "window": 0, "positive": 0, "rows": [],
    }


def test_date_cutoff_stock_version_and_missing_prices_are_separate():
    result = review(
        signal(0, code="000001"), signal(1, version="demo-v2"),
        signal(2, known_on=None), signal(3, known_on="2026-01-09"),
        signal(4, signal_date="2026-01-08", known_on=None),
        signal(5, signal_date="2026-01-09", known_on="2026-01-14"),
        signal(6, next_open=None), signal(7, third_close=None), signal(8, period_low=None),
        signal(9, known_on=STOCK["date"], next_open=10, third_close=9.7, period_low=9.4),
    )
    assert (result["other"], result["pending"], result["total"]) == (2, 5, 1)
    assert result["status"] == "limited" and not result["reasons"]
    assert result["streak"] == 1
    assert result["rows"] == [{
        "signal_date": signal(9)["signal_date"], "known_on": STOCK["date"],
        "return_pct": -3.0, "low_pct": -6.0,
    }]


def test_future_signals_do_not_even_change_the_pending_count():
    assert review(signal(0), signal(32), signal(33, version="next")) == review(signal(0))


def test_streak_uses_signal_order_and_distinguishes_flat_from_negative():
    result = review(signal(2, 100), signal(0, 101), signal(1, 99, known_on=STOCK["date"]))
    assert result["status"] == "review" and result["streak"] == 2
    assert len(result["reasons"]) == 1 and "持平" in result["reasons"][0]
    assert [row["return_pct"] for row in result["rows"]] == [0, -1, 1]


@pytest.mark.parametrize("weekday, days_to_third_close", [(0, 3), (1, 3), (2, 5), (3, 5), (4, 5)])
def test_third_close_cannot_be_known_before_three_weekdays(weekday, days_to_third_close):
    day = date(2025, 6, 9) + timedelta(days=weekday)
    known = day + timedelta(days=days_to_third_close)
    row = signal(signal_date=day.isoformat(), known_on=known.isoformat())
    assert review(row)["total"] == 1
    with pytest.raises(ValueError, match="known_on"):
        review({**row, "known_on": (known - timedelta(days=1)).isoformat()})


def test_only_one_result_per_day_even_with_pending_and_future_revisions():
    old = signal(0, 99)
    result = review(old, dict(old), signal(0, known_on=None), signal(0, 105, known_on="2026-01-09"))
    assert result == review(old)
    assert review(signal(0, known_on=None), signal(0, known_on=None))["pending"] == 1
    for change in ({"third_close": 98}, {"known_on": "2025-06-20"}, {"period_low": 80}):
        with pytest.raises(ValueError, match="signal_date"):
            review(old, {**old, **change})


@pytest.mark.parametrize("closes, status, count", [
    ([99] * 8 + [101], "limited", 0),
    ([99] * 5 + [101] * 5, "review", 1),
    ([99] * 4 + [101] * 6, "normal", 0),
    ([101] * 8 + [100, 99], "review", 1),
    ([101] * 3 + [99] * 12, "review", 2),
    ([99] * 4 + [101] * 9 + [100.000001], "normal", 0),
])
def test_rolling_and_streak_rules_match_supervisor(closes, status, count):
    from youzi.rules import supervisor

    rows = [signal(i, close) for i, close in enumerate(closes)]
    original = rows.copy()
    result = review(*reversed(rows))
    outputs = [{"ret": close - 100, "win": int(close > 100)} for close in closes]
    n, rate, _ = supervisor._wr(outputs[-supervisor.ROLL_N:])
    streak = supervisor._consec_losses(outputs)
    assert result["status"] == status and len(result["reasons"]) == count
    assert count == (streak >= supervisor.MAX_CONSEC_LOSS) + (
        n == supervisor.ROLL_N and rate < supervisor.WINRATE_FLOOR
    )
    assert result["total"] == len(closes) and result["window"] == n
    assert result["positive"] / n == rate and result["streak"] == streak
    assert [row["signal_date"] for row in result["rows"]] == [
        row["signal_date"] for row in original[-n:][::-1]
    ]


@pytest.mark.parametrize("change", [
    {"code": "００００００"}, {"code": 1}, {"version": ""}, {"version": "x" * 61},
    {"version": "v1 "}, {"version": "v\n1"}, {"date": "20260230"}, {"date": "2026-02-30"},
    {"date": "2026-01-10"}, {"previous_signals": None}, {"previous_signals": {}},
    {"previous_signals": ["record"]},
])
def test_rejects_invalid_snapshot_or_shape(change):
    with pytest.raises(ValueError):
        review_signals({**STOCK, **change})


@pytest.mark.parametrize("change", [
    {"code": None}, {"version": False}, {"known_on": ""}, {"signal_date": "2025-02-29"},
    {"signal_date": "20250609"}, {"signal_date": "2025-06-08"},
    {"known_on": "2025-06-10"}, {"known_on": "2025-06-08"},
    {"signal_date": "2025-06-13", "known_on": "2025-06-17"},
    {"next_open": True}, {"third_close": "100"}, {"period_low": float("nan")},
    {"third_close": float("inf")}, {"third_close": 10 ** 400}, {"next_open": 0},
    {"period_low": -3}, {"period_low": 101}, {"period_low": 99, "third_close": 98},
])
def test_rejects_invalid_rows_with_field_context(change):
    with pytest.raises(ValueError, match=r"previous_signals\[0\]"):
        review(signal(**change))


def test_requires_explicit_knowledge_date_and_tolerates_unobserved_prices():
    row = signal()
    del row["known_on"]
    with pytest.raises(ValueError, match="known_on"):
        review(row)
    del row["third_close"]
    assert review({**row, "known_on": "2025-06-12"})["pending"] == 1
