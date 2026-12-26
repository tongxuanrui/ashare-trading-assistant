"""Synthetic checks for opening fills versus later exits in the ZB/AB replay."""
from datetime import date, timedelta
from pathlib import Path
import runpy
import socket
import sys
from types import SimpleNamespace

import pytest


def offline_only(*args, **kwargs):
    raise AssertionError("This regression must not access the network or market data")


@pytest.fixture(scope="module")
def engine():
    # Import the actual checkout code, but not database, credentials or feed adapters.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", offline_only)
        patch.setattr(socket, "create_connection", offline_only)
        patch.setitem(sys.modules, "core.l2_pg", SimpleNamespace(fetchall_dict=offline_only))
        patch.setitem(sys.modules, "core.tushare_proxy", SimpleNamespace(get_proxy=offline_only))
        patch.setattr(sys, "path", sys.path.copy())
        yield runpy.run_path(str(Path(__file__).resolve().parents[1] / "services" / "zb_six_month_account_backtest.py"))


# Number of sessions to the closing time stop and AB starter size in broad_uptrend.
MODES = {
    "simulate": (10, .15),
    "simulate_philosophy": (20, .12),
    "simulate_effective_overlay": (10, .125),
}


def bar(price):
    return dict(open=price, high=round(price * 1.022, 2),
                low=round(price * .978, 2), close=price)


def signal(code, score):
    return dict(code=code, mode="AB", score=score, exit_profile=dict(
        band="medium", atr_pct=4, hard_stop=.07, arm=.045, trail=.03, max_hold=10,
    ))


def replay(engine, mode, book, *, low=None, close=None):
    horizon, starter = MODES[mode]
    # First signal on day 0, first purchase on day 1. The final day is either
    # the next session (intraday stop) or exactly the holding deadline.
    n_days = horizon + 2 if close is not None else 3
    dates = [(date(2026, 3, 2) + timedelta(days=i + (i // 5) * 2)).strftime("%Y%m%d")
             for i in range(n_days)]
    count = {"repeat": 1, "full": 5, "spare": 1}[book]
    held = [f"{i:06d}" for i in range(count)]
    candidate = held[0] if book == "repeat" else "000009"
    # A weaker repeat signal cannot trigger an overlay top-up. For full-book
    # closing tests choose a one-lot price at the boundary of the opening budget.
    # A non-causal replay lets only the higher future close finance that lot.
    price = round(150_000 * starter * .998 / 100, 2) if book == "full" and close is not None else 10
    signals = {dates[0]: [signal(code, 80) for code in held],
               dates[-2]: [signal(candidate, 70)]}
    prices = {code: {day: bar(10 if code in held else price) for day in dates}
              for code in set(held + [candidate])}
    last = prices[held[0]][dates[-1]]
    if low is not None:
        last["low"] = low
    if close is not None:
        last["close"] = close
    regimes = dict.fromkeys(dates, "broad_uptrend")
    sectors = {(code, day): f"industry-{code}" for code in prices for day in dates}
    kwargs = dict(dates=dates, signals=signals, prices=prices)
    if mode == "simulate":
        kwargs.update(allowed_modes={"AB"})
    else:
        kwargs.update(market_regimes=regimes, stock_sectors=sectors)
        if mode == "simulate_philosophy":
            kwargs.update(scores={}, l2={}, sector_regimes={})
    result = engine[mode](**kwargs)
    exits = result.get("trades", result.get("closed_cycle_details"))
    assert all(row["entry_date"] == dates[1] and row["exit_date"] == dates[-1] for row in exits)
    assert not result.get("add_actions")
    return result["entries"], len(exits), result["ending_positions"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("book", ["repeat", "full", "spare"])
def test_low_after_open_cannot_release_a_slot_at_open(engine, mode, book):
    ordinary = replay(engine, mode, book, low=9.8)
    stop = replay(engine, mode, book, low=9.0)
    # Same stock already held or all five slots taken. With a spare slot a
    # distinct candidate must still be bought, so suppressing all buys fails.
    allowed = {"repeat": 1, "full": 5, "spare": 2}[book]
    assert ordinary == (allowed, 0, allowed)
    assert stop == (allowed, 1, allowed - 1), (ordinary, stop)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("book", ["repeat", "full", "spare"])
def test_closing_exit_cannot_free_or_finance_an_opening_slot(engine, mode, book):
    weaker = replay(engine, mode, book, close=9.8)
    stronger = replay(engine, mode, book, close=10.2)
    sold = 5 if book == "full" else 1
    new_buys = int(book == "spare")
    expected = (sold + new_buys, sold, new_buys)
    assert weaker == stronger == expected, (weaker, stronger)


def layered_replay(engine, mode, *, opening=9.9, low=9.0, close=9.8):
    dates = ["20260302", "20260303", "20260304"]
    code = "990001"
    prices = {code: {day: bar(10) for day in dates}}
    prices[code][dates[1]]["close"] = 9.9
    prices[code][dates[2]].update(open=opening, low=low, close=close)
    kwargs = dict(
        dates=dates, signals={day: [signal(code, 80)] for day in dates[:2]},
        prices=prices, market_regimes=dict.fromkeys(dates, "broad_uptrend"), stock_sectors={},
    )
    if mode == "simulate_philosophy":
        kwargs.update(scores={(code, dates[1]): {"score": 80}},
                      l2={(code, dates[1]): {"super_net_1m": 500_000}}, sector_regimes={})
    return engine[mode](**kwargs)


@pytest.mark.parametrize(("mode", "added_shares"), [
    ("simulate_philosophy", 900), ("simulate_effective_overlay", 400),
])
def test_only_overnight_lots_can_be_sold_after_an_opening_add(engine, mode, added_shares):
    no_stop = layered_replay(engine, mode, low=9.75)
    stopped = layered_replay(engine, mode)
    higher_close = layered_replay(engine, mode, close=10)
    for result in (no_stop, stopped, higher_close):
        assert result["add_actions"] == 1
        assert result["ending_positions"] == 1
    # Only the opening addition should still be exposed to the closing price.
    delta = higher_close["ending_equity"] - stopped["ending_equity"]
    assert delta == pytest.approx(added_shares * .2)
    gap = layered_replay(engine, mode, opening=9)
    assert gap["add_actions"] == 0 and gap["ending_positions"] == 0


def test_opening_trail_reduction_is_not_erased_by_a_later_stop(engine):
    dates = ["20260302", "20260303", "20260304", "20260305"]
    code = "990001"
    bars = {day: bar(10) for day in dates}
    bars[dates[2]].update(high=10.6)
    bars[dates[3]].update(open=10.15, low=9)
    result = engine["simulate_philosophy"](
        dates, {dates[0]: [signal(code, 80)]}, {code: bars}, {}, {}, {}, {}, {},
    )
    # The 1,700-share lot loses 500 shares at the open and the remaining
    # 1,200 at the hard stop. Include the model's slippage, fee and tax.
    cost = 1700 * 10 * 1.0005 + 5
    first = 500 * 10.15 * .9995
    second = 1200 * cost / 1700 * .93 * .9995
    expected = 150_000 - cost + (first + second) * .9995 - 10
    assert result["ending_equity"] == pytest.approx(round(expected, 2), abs=.01)
    assert result["ending_positions"] == 0


def test_overlay_keeps_a_new_lot_after_stopping_only_the_carried_lot(engine):
    dates = ["20260302", "20260303", "20260304", "20260305"]
    code = "990001"
    bars = {day: bar(10) for day in dates}
    for day in dates[2:]:
        bars[day].update(low=9)
    result = engine["simulate_effective_overlay"](
        dates, {day: [signal(code, 80)] for day in dates[:2]},
        {code: bars}, dict.fromkeys(dates, "broad_uptrend"), {},
    )
    assert result["entries"] == result["add_actions"] == result["separated_adds"] == 1
    assert result["ending_positions"] == 0
    assert [(t["entry_date"], t["exit_date"], t["layers"]) for t in result["trades"]] == [
        (dates[1], dates[2], 1), (dates[2], dates[3], 1),
    ]


@pytest.mark.parametrize("high", [10.1, 10.6])
def test_duplicate_signal_cannot_add_to_a_position_just_opened(engine, high):
    dates = ["20260302", "20260303", "20260304"]
    code = "990001"
    bars = {day: bar(10) for day in dates}
    bars[dates[-1]]["high"] = high
    result = engine["simulate_effective_overlay"](
        dates, {dates[1]: [signal(code, 80), signal(code, 85)]},
        {code: bars}, dict.fromkeys(dates, "broad_uptrend"), {},
    )
    assert result["entries"] == 1 and result["add_actions"] == 0


def test_pending_opening_exit_counts_the_exit_session(engine):
    dates = ["20260302", "20260303", "20260304", "20260305"]
    code = "990001"
    result = engine["simulate_philosophy"](
        dates, {dates[0]: [signal(code, 80)]}, {code: {day: bar(10) for day in dates}},
        {(code, day): {"score": 35} for day in dates},
        {(code, day): {"super_net_1m": -1} for day in dates}, {}, {}, {},
    )
    cycle, = result["closed_cycle_details"]
    assert cycle["reason"] == "trend_break"
    assert cycle["exit_date"] == dates[3] and cycle["hold_sessions"] == 2
