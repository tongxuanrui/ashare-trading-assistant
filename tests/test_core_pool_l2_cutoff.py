"""Replay the monitor's aggregate query against synthetic, in-memory prints."""

from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from core import core_pool_opportunity_monitor as monitor


DAY = "2026-01-08"
NOW = datetime.fromisoformat(DAY + "T10:00:00.123456+08:00")


@pytest.fixture
def prints(monkeypatch):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE l2_trans (
        code TEXT, trade_date TEXT, trade_time INTEGER, created_at TEXT,
        bs_flag TEXT, trade_amount INTEGER, buy_no INTEGER, sell_no INTEGER
    )""")

    def query(sql, args):
        # Adapt only PostgreSQL casts and bindings. Run the real predicates,
        # aggregates and millisecond comparisons, including late-arriving rows.
        sql = sql.replace("trade_time::bigint", "trade_time")
        sql = sql.replace("code=ANY(%s)", "code IN (%s)").replace("%s", "?")
        bound = []
        for arg in args:
            if isinstance(arg, list):
                code, = arg
                bound.append(code)
            elif isinstance(arg, datetime):
                bound.append(arg.astimezone(timezone.utc).isoformat(timespec="microseconds"))
            else:
                bound.append(str(arg) if not isinstance(arg, int) else arg)
        return [dict(row) for row in db.execute(sql, bound)]

    monkeypatch.setattr(monitor, "fetchall_dict", query)

    def add(clock, side, amount, *, at=NOW, code="000001", day=DAY, mismatch=False):
        stamp = at.astimezone(timezone.utc).isoformat(timespec="microseconds") if at else None
        buy, sell = (2, 1) if (side == "B") != mismatch else (1, 2)
        db.execute("INSERT INTO l2_trans VALUES (?,?,?,?,?,?,?,?)",
                   (code, day, clock, stamp, side, amount, buy, sell))

    try:
        yield add
    finally:
        db.close()


@pytest.mark.parametrize("now", [NOW, NOW.replace(tzinfo=None), NOW.astimezone(timezone.utc)])
def test_future_trades_never_change_any_aggregate(prints, now):
    # Inclusive 09:50:00.123 and 09:55:00.123 boundaries; milliseconds matter.
    prints(95000122, "B", 100)
    prints(95000123, "S", 200)
    prints(95500122, "S", 300)
    prints(95500123, "B", 300_000)
    prints(100000123, "S", 400_000)
    actual = monitor.load_l2_evidence(["000001"], now)
    assert actual["000001"] == {
        "code": "000001", "trans_count": 5, "direction_valid_count": 5,
        "direction_mismatch_count": 0, "latest_at": NOW.astimezone(timezone.utc).isoformat(),
        "buy_amount": 300_100, "sell_amount": 400_500, "big_buy": 300_000, "big_sell": 400_000,
        "net_prev_5m": -500, "net_5m": -100_000,
    }
    # Timestamp ahead of the scan despite early ingestion, or an earlier print
    # delivered/backfilled after the scan. Neither was available in this round.
    prints(100000124, "B", 1_000_000, mismatch=True)
    prints(145959999, "B", 9_000_000)
    prints(95959999, "S", 2_000_000, at=NOW + timedelta(microseconds=1))
    prints(94500000, "B", 8_000_000, at=NOW + timedelta(days=1))
    prints(95959999, "B", 3_000_000, at=None)
    prints(95959999, "B", 3_000_000, day="2026-01-07")
    prints(95959999, "B", 3_000_000, code="000002")
    assert monitor.load_l2_evidence(["000001"], now) == actual


def test_empty_until_visible_in_both_clocks(prints):
    prints(100000124, "B", 300_000, at=NOW + timedelta(milliseconds=2))
    prints(95959000, "C", 20)
    assert monitor.load_l2_evidence(["000001"], NOW) == {}
    assert monitor.load_l2_evidence(["000001"], NOW + timedelta(milliseconds=1)) == {}
    observed = monitor.load_l2_evidence(["000001"], NOW + timedelta(milliseconds=2))
    assert observed["000001"]["net_5m"] == 300_000
    assert observed["000001"]["trans_count"] == 1


@pytest.mark.parametrize("age,stale", [(-0.001, True), (0, False), (90, False), (90.001, True)])
def test_freshness_gate_rejects_negative_ages(age, stale):
    _, failures = monitor.evaluate_intraday_gate(l2={}, pct=0, age_seconds=age)
    assert ("l2_stale" in failures) is stale
