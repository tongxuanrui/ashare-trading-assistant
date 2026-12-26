"""离线回归。没有成交证据时不能把候选股算进通过名单。"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from core import level2_tasks, stock_picker
from services.level2 import (
    L2ValidationStatus as Status,
    Level2StockValidator,
    enhance_stock_picks_with_l2,
    format_l2_enhanced_picks,
    monitor,
    stock_validator,
)

CODE = "000001"
BEIJING = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    clock = Mock(return_value=datetime(2025, 1, 3, 10, tzinfo=BEIJING).astimezone().replace(tzinfo=None))
    monkeypatch.setattr(monitor, "_now", clock)
    monkeypatch.setattr(stock_validator, "_now", clock)
    return clock


def _trade(validator, side, volume=100, **overrides):
    data = dict(code=CODE, bs_flag=side, price=10, volume=volume,
                time="093100000", timestamp=monitor._now())
    data.update(overrides)
    validator.fund_monitor.on_trans(data)
    validator.big_order_monitor.on_trans(data)


def test_validator_imports_without_mqtt_dependency():
    subprocess.run(
        [sys.executable, "-B", "-S", "-X", "utf8", "-c",
         "from services.level2 import Level2StockValidator; "
         "assert Level2StockValidator().validate_stock('000001').net_inflow is None"],
        cwd=Path(__file__).resolve().parents[1], check=True, timeout=15,
    )


def test_missing_data_stays_visible_but_never_passes():
    validator = Level2StockValidator()
    _trade(validator, "C")
    _trade(validator, "B", volume=0)
    _trade(validator, "B", price=float("nan"))
    assert validator.big_order_monitor.get_stats(CODE) == {}
    enhanced = enhance_stock_picks_with_l2({"候选": [CODE]}, validator)
    result = enhanced["候选"][0][1].to_dict()
    assert result["status"] == "数据不足"
    for key in ("net_inflow", "big_buy_count", "big_sell_count"):
        assert result[key] is None
    for report in (validator.get_recommendation(CODE), format_l2_enhanced_picks(enhanced),
                   stock_picker.format_l2_enhanced_picks(enhanced)):
        assert "数据不足" in report
        assert "中性" not in report and "0万" not in report
    assert validator.filter_by_level2([CODE], Status.AVOID) == []
    assert stock_picker.filter_picks_by_l2(enhanced, "建议回避") == {"候选": []}


def test_valid_zero_and_recovery_without_cached_conclusions(monkeypatch):
    validator = Level2StockValidator()
    monkeypatch.setattr(level2_tasks, "get_l2_validator", lambda: validator)
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA
    _trade(validator, "B")
    _trade(validator, "S")
    balanced = validator.validate_stock(CODE)
    assert balanced.status is Status.NEUTRAL
    assert balanced.net_inflow == balanced.big_buy_count == balanced.big_sell_count == 0
    assert validator.filter_by_level2([CODE]) == [CODE]
    _trade(validator, "B", volume=1_200_000)
    ready = level2_tasks.task_level2_entry_timing([CODE])["ready"]
    assert ready == [{"code": CODE, "reason": Status.STRONG_BUY.value,
                      "net_inflow": 1200, "big_buy": 1}]
    validator.fund_monitor.reset()
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA


def test_incomplete_or_expired_flow():
    validator = Level2StockValidator()
    validator.fund_monitor.on_trans(dict(code=CODE, bs_flag="B", price=10, volume=1_200_000))
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA
    _trade(validator, "B", timestamp=monitor._now() - timedelta(hours=1))
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA


def test_fresh_flow_cannot_reuse_stale_big_order_counts():
    validator = Level2StockValidator()
    _trade(validator, "B", volume=1_200_000, timestamp=monitor._now() - timedelta(hours=1))
    validator.fund_monitor.on_trans(dict(code=CODE, bs_flag="B", price=10, volume=100))
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA


def test_precomputed_snapshot_must_be_complete_and_is_not_cached():
    validator = Level2StockValidator()
    snapshot = dict(net_amount=1200, big_buy_count=1, big_sell_count=0)
    assert validator.validate_stock(CODE, snapshot).status is Status.STRONG_BUY
    for incomplete in ({}, {"net_amount": 1200}, dict(snapshot, code="000002"),
                       dict(snapshot, net_amount=float("inf")), dict(snapshot, big_buy_count=True),
                       dict(snapshot, big_sell_count=-1), dict(snapshot, last_update=None)):
        assert validator.validate_stock(CODE, incomplete).status is Status.INSUFFICIENT_DATA
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA


@pytest.mark.parametrize("mode", ["missing", "unavailable", "error"])
def test_empty_or_failed_validation_is_never_ready(monkeypatch, mode):
    validator = Level2StockValidator()
    if mode == "unavailable":
        validator = None
    elif mode == "error":
        validator = Mock()
        validator.validate_stock.side_effect = RuntimeError("offline")
    monkeypatch.setattr(stock_picker, "run_stock_picking", lambda: {"候选": [CODE]})
    monkeypatch.setattr(stock_picker, "_get_l2_validator", lambda: validator)
    monkeypatch.setattr(level2_tasks, "get_l2_validator", lambda: validator)
    picks = level2_tasks.task_level2_stock_picking()
    assert picks["filtered"] == {"候选": []}
    assert "数据不足" in picks["report"] and CODE in picks["report"]
    entry = level2_tasks.task_level2_entry_timing([CODE])
    assert entry["ready"] == []
    assert [item["code"] for item in entry["wait"]] == [CODE]
    assert entry["wait"][0]["net_inflow"] is None


def test_new_market_day_resets_totals_and_rejects_delayed_trades(fixed_clock):
    validator = Level2StockValidator()
    previous = datetime(2025, 1, 2, 23, 59, tzinfo=BEIJING)
    fixed_clock.return_value = previous.astimezone().replace(tzinfo=None)
    _trade(validator, "B", volume=1_200_000, timestamp=previous)
    assert validator.validate_stock(CODE).status is Status.STRONG_BUY

    # 北京时间跨日，距上一笔仅两分钟，仍不可沿用上日结论。
    fixed_clock.return_value += timedelta(minutes=2)
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA
    _trade(validator, "S")
    _trade(validator, "B", volume=1_200_000, timestamp=previous)
    result = validator.validate_stock(CODE)
    assert result.net_inflow == -0.1
    assert result.big_buy_count == 0
    assert validator.big_order_monitor.get_recent_big_orders() == []


def test_legacy_fund_flow_matches_only_the_same_amounts_and_time():
    validator = Level2StockValidator()
    current = datetime(2025, 1, 3, 2, tzinfo=timezone.utc)
    _trade(validator, "B", volume=1_200_000, timestamp=current)
    summary = monitor.FundFlow(CODE, buy_amount=1200, last_update=current.astimezone(BEIJING))
    assert validator.validate_stock(CODE, summary).status is Status.STRONG_BUY
    summary.buy_amount = 1300
    assert validator.validate_stock(CODE, summary).status is Status.INSUFFICIENT_DATA
    summary.buy_amount = 1200
    summary.last_update -= timedelta(minutes=1)
    assert validator.validate_stock(CODE, summary).status is Status.INSUFFICIENT_DATA


def test_expired_pair_cannot_pass_even_if_totals_agree():
    validator = Level2StockValidator()
    _trade(validator, "B", volume=1_200_000, timestamp=monitor._now() - timedelta(minutes=31))
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA


def test_invalid_trades_cannot_pollute_the_next_valid_event():
    validator = Level2StockValidator()
    for stamp in (None, "unknown", monitor._now() + timedelta(minutes=1)):
        _trade(validator, "B", volume=1_200_000, timestamp=stamp)
    _trade(validator, "B", volume=1_200_000.5)
    _trade(validator, "B", volume=10**400)
    _trade(validator, "S")
    result = validator.validate_stock(CODE)
    assert result.net_inflow == -0.1
    assert result.big_buy_count == 0
    snapshot = dict(net_amount=10**400, big_buy_count=1, big_sell_count=0)
    assert validator.validate_stock(CODE, snapshot).status is Status.INSUFFICIENT_DATA


@pytest.mark.parametrize("side", ["fund", "big"])
def test_one_monitor_missing_a_trade_cannot_pass_after_the_next_trade(side):
    validator = Level2StockValidator()
    _trade(validator, "B")
    target = validator.fund_monitor if side == "fund" else validator.big_order_monitor
    target.on_trans(dict(code=CODE, bs_flag="B", price=10, volume=1_200_000))
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA
    _trade(validator, "S")
    assert validator.filter_by_level2([CODE], Status.AVOID) == []


def test_equal_counts_do_not_prove_the_same_trades():
    validator = Level2StockValidator()
    buy = dict(code=CODE, bs_flag="B", price=10, volume=1_200_000)
    validator.fund_monitor.on_trans(buy)
    validator.big_order_monitor.on_trans(dict(buy, bs_flag="S"))
    _trade(validator, "S")
    assert validator.validate_stock(CODE).status is Status.INSUFFICIENT_DATA


def test_validation_tasks_share_one_monitor_and_retry_initialization(monkeypatch):
    monkeypatch.setattr(stock_picker, "_level2_validator", None)
    with monkeypatch.context() as patch:
        patch.setattr("services.level2.Level2StockValidator", Mock(side_effect=RuntimeError("offline")))
        assert level2_tasks.get_l2_validator() is None
    validator = level2_tasks.get_l2_validator()
    assert validator is stock_picker._get_l2_validator()
    _trade(validator, "B", volume=1_200_000)
    monkeypatch.setattr(stock_picker, "run_stock_picking", lambda: {"候选": [CODE]})
    assert level2_tasks.task_level2_stock_picking()["filtered"] == {"候选": [CODE]}
    assert level2_tasks.task_level2_entry_timing([CODE])["ready"][0]["code"] == CODE
