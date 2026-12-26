"""Offline checks for snapshot quality and observed price windows."""
import json
import sys
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from ashare_assistant.__main__ import analyze_market, historical_outcome, holdings_risk, main
from core.market_adaptive import MarketAdaptiveSystem
from core.market_state import detect_market_state
from core.outcome_backfill import _fetch_daily, backfill_due, compute_outcome
from core.signal_event_store import connect, record_snapshot_events
from core.strategy_adjuster import adjust_strategy_weights


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SIGNAL = {"trade_date": date(2026, 1, 5), "raw_result_json": '{"close":10}'}


@pytest.fixture
def bars():
    return pd.read_csv(EXAMPLES / "historical_prices.csv")


def snapshot():
    return json.loads((EXAMPLES / "market_snapshot.json").read_text(encoding="utf-8"))["market"]


@pytest.mark.parametrize(("name", "field", "suffix", "reason"), [
    ("historical_prices.csv", "close", "0", "duplicate CSV column"),
    ("historical_prices.csv", " Close ", "0", "duplicate CSV column"),
    ("trading_dates.csv", "trade_date", "2026-01-01", "duplicate CSV column"),
    ("historical_prices.csv", "", "0", "empty CSV column"),
    ("historical_prices.csv", None, "0", "line 2"),
    ("trading_dates.csv", None, "2026-01-02", "line 2"),
    ("historical_prices.csv", "volume", None, "line 2"),
])
def test_replay_refuses_ambiguous_input_before_reporting_results(
    name, field, suffix, reason, tmp_path, monkeypatch, capsys,
):
    rows = (EXAMPLES / name).read_text(encoding="utf-8").splitlines()
    if field is not None:
        rows[0] += "," + field
    if suffix is not None:
        rows[1:] = [row + "," + suffix for row in rows[1:]]
    (tmp_path / name).write_text("\n".join(rows), encoding="utf-8-sig")
    prices = (tmp_path if name == "historical_prices.csv" else EXAMPLES) / "historical_prices.csv"
    calendar = (tmp_path if name == "trading_dates.csv" else EXAMPLES) / "trading_dates.csv"
    monkeypatch.setattr(sys, "argv", ["ashare_assistant", "outcome", "--date", "2026-01-05",
                                     "--close", "10", "--prices", str(prices), "--calendar", str(calendar)])
    with pytest.raises(SystemExit) as exc:
        main()
    output = capsys.readouterr()
    assert exc.value.code == 2 and not output.out
    assert name in output.err and reason in output.err


def test_snapshot_rejects_duplicate_risk_values(tmp_path, monkeypatch, capsys):
    path = tmp_path / "ambiguous.json"
    path.write_text('{"risk":{"probability":0.6,"probability":0.1}}', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["ashare_assistant", "market", "--input", str(path)])
    with pytest.raises(SystemExit) as exc:
        main()
    output = capsys.readouterr()
    assert exc.value.code == 2 and not output.out and "duplicate JSON key 'probability'" in output.err


def test_cli_rejects_missing_market_and_negative_price(tmp_path, monkeypatch, capsys):
    market = tmp_path / "bad.json"
    market.write_text('{"market":{},"risk":{"probability":0.6,"severity":0.06}}', encoding="utf-8")
    prices = tmp_path / "bad.csv"
    prices.write_text((EXAMPLES / "historical_prices.csv").read_text(encoding="utf-8")
                      .replace("10.20", "-1", 1), encoding="utf-8")
    for args, field in [
        (["market", "--input", str(market)], "index_sh"),
        (["outcome", "--date", "2026-01-05", "--close", "10", "--prices", str(prices)], "close"),
    ]:
        monkeypatch.setattr(sys, "argv", ["ashare_assistant", *args])
        with pytest.raises(SystemExit) as exc:
            main()
        output = capsys.readouterr()
        assert exc.value.code == 2 and not output.out and field in output.err


@pytest.mark.parametrize("replacement", [
    {"index_sh": {"change_pct": float("nan")}},
    {"volatility": -1},
    {"market_breadth": {"up": 100, "down": 20}},
    {"market_breadth": {"up": 0, "down": 0, "limit_up": 0, "limit_down": 0}},
    {"market_breadth": {"up": 1, "down": 2, "limit_up": 2, "limit_down": 0}},
])
def test_incomplete_market_does_not_issue_weights(replacement):
    data = {**snapshot(), **replacement}
    state, score, details = detect_market_state(data)
    assert state == "unknown" and "error" in details
    assert adjust_strategy_weights(state, score) == {}
    with pytest.raises(ValueError, match="market"):
        analyze_market(data)


def test_market_cache_does_not_mask_invalid_input_or_failed_refresh(monkeypatch):
    assert analyze_market(snapshot())["confidence_kind"] == "rule_score"
    system = MarketAdaptiveSystem()
    fetch = Mock(return_value=snapshot())
    monkeypatch.setattr(system, "_fetch_market_data", fetch)
    first = system.analyze()
    assert first["market_state"] == "trend_up"
    first["adjusted_weights"].clear()
    cached = system.analyze()
    assert cached["cached"] and cached["adjusted_weights"]
    cached["adjusted_weights"].clear()
    assert system.analyze()["adjusted_weights"]
    assert system.analyze({})["adjusted_weights"] == {}
    fetch.side_effect = OSError("offline")
    assert system.analyze(force_refresh=True)["market_state"] == "unknown"
    assert system.analyze()["adjusted_weights"] == {}


@pytest.mark.parametrize("state", ["trend_up", "trend_down", "consolidation", "panic", "euphoria", "reversal"])
def test_rule_score_scales_strategy_weights_without_inverting_the_direction(state):
    low, mid, high = [adjust_strategy_weights(state, score) for score in (0, .5, 1)]
    assert low.keys() == mid.keys() == high.keys() and len(high) == 10
    assert all(0.1 <= low[key] <= mid[key] <= high[key] <= 1.5 for key in high)
    if state == "trend_down":
        assert [result["ma_bullish"] for result in (low, mid, high)] == [.14, .17, .20]


@pytest.mark.parametrize("invalid", [True, None, "0.8", -0.1, 1.1, float("nan"), float("inf")])
def test_rule_score_rejects_invalid_numbers(invalid):
    with pytest.raises(ValueError, match="rule score"):
        adjust_strategy_weights("trend_up", invalid)


def test_market_tasks_stop_without_data(monkeypatch):
    from core import heartbeat_tasks_market as tasks

    monkeypatch.setattr(tasks, "send_text_message", Mock())
    monkeypatch.setattr(tasks, "_last_market_state", "trend_up")
    monkeypatch.setattr(tasks, "analyze_market", Mock(return_value=MarketAdaptiveSystem().analyze({})))
    assert not tasks.task_market_state_analysis()["success"]
    assert not tasks.task_intraday_market_check()["success"]
    assert tasks._last_market_state == "trend_up"
    assert not tasks.should_execute_strategy("ma_bullish", "typo")
    tasks.analyze_market.side_effect = OSError("offline")
    assert tasks.get_weighted_stock_picker_strategies() == {}
    assert not tasks.should_execute_strategy("ma_bullish")
    tasks.send_text_message.assert_not_called()


def test_forced_refresh_and_state_change_keep_old_and_new_values_separate(monkeypatch):
    from core import heartbeat_tasks_market as tasks, market_adaptive

    system = MarketAdaptiveSystem()
    monkeypatch.setattr(market_adaptive, "_adaptive_system", system)
    data = Mock(return_value=snapshot())
    monkeypatch.setattr(system, "_fetch_market_data", data)
    monkeypatch.setattr(tasks, "_last_market_state", "trend_down")
    monkeypatch.setattr(tasks, "_last_state_change_time", None)
    monkeypatch.setattr(tasks, "_state_alert_sent_today", set())
    monkeypatch.setattr(tasks, "send_text_message", Mock(return_value=False))
    system.analyze()
    result = tasks.task_intraday_market_check(force_check=True)
    assert data.call_count == 2
    assert result["old_state"] == "trend_down" and result["new_state"] == "trend_up"
    assert not result["alert_sent"] and not tasks._state_alert_sent_today
    tasks.send_text_message.assert_called_once()


@pytest.mark.parametrize(("field", "invalid"), [
    ("open", 0), ("close", -1), ("pre_close", float("inf")), ("high", float("nan")),
    ("low", False), ("amount", "bad"), ("amount", -1), ("amount", float("inf")),
])
def test_invalid_price_or_amount_is_rejected_even_in_later_bars(bars, field, invalid):
    bars[field] = bars[field].astype(object)
    bars.loc[3, field] = invalid
    with pytest.raises(ValueError, match=field):
        compute_outcome(SIGNAL, bars)


def test_invalid_ranges_and_duplicate_normalized_dates(bars):
    with pytest.raises(ValueError, match="between low and high"):
        compute_outcome(SIGNAL, bars.assign(high=10.0))
    bars.loc[1, "trade_date"] = "20260106"
    with pytest.raises(ValueError, match="one data row"):
        compute_outcome(SIGNAL, bars)


def test_coverage_describes_observed_rows_only(bars):
    bars.loc[0, "amount"] = 0
    bars.loc[4, "trade_date"] = "2026-02-05"
    result = compute_outcome(SIGNAL, bars.iloc[::-1])
    assert result["status"] == "complete" and result["window_basis"] == "observed_rows"
    assert result["calendar_verified"] is False
    assert result["observation_dates"] == bars["trade_date"].tolist()
    assert result["tradable_at_open"] == 0 and result["net_return"] is None
    pending = compute_outcome(SIGNAL, bars, as_of=SIGNAL["trade_date"])
    assert pending["status"] == "pending" and pending["observation_dates"] == []


def test_provider_backfill_requests_uncapped_bars(monkeypatch):
    proxy = Mock()
    monkeypatch.setitem(sys.modules, "core.tushare_proxy", proxy)
    _fetch_daily("600001", "20260106", "20261202")
    proxy.get_proxy.return_value.daily.assert_called_once_with(
        ts_code="600001.SH", start_date="20260106", end_date="20261202", limit=None,
    )


def test_replay_can_check_trading_days_without_guessing_weekends(tmp_path, bars):
    calendar = EXAMPLES / "trading_dates.csv"
    result = historical_outcome("2026-01-05", 10, EXAMPLES / "historical_prices.csv", calendar_path=calendar)
    assert result["status"] == "complete" and result["calendar_verified"]
    assert result["window_basis"] == "trading_calendar" and result["observation_dates"][-1] == "2026-01-12"
    file = tmp_path / "prices.csv"
    bars.iloc[:2].to_csv(file, index=False)
    partial = historical_outcome("2026-01-05", 10, file, calendar_path=calendar)
    assert partial["status"] == "partial" and "return_3d" not in partial
    bars.loc[1, "trade_date"] = "2026-01-13"
    bars.to_csv(file, index=False)
    with pytest.raises(ValueError, match="expected 2026-01-07, got 2026-01-08"):
        historical_outcome("2026-01-05", 10, file, calendar_path=calendar)


@pytest.mark.parametrize("sessions", [[], ["2026-01-05"], ["20260105", "2026-01-05"]])
def test_bad_reference_calendar_is_rejected(sessions, bars):
    with pytest.raises(ValueError, match="calendar"):
        compute_outcome(SIGNAL, bars, trading_dates=sessions)


@pytest.mark.parametrize(("success", "loss", "level"), [
    (0, 0.04, "Unacceptable"), (0.05, 0.04, "Unacceptable"), (0.3, 0.10, "High"),
    (0.5, 0.08, "Medium"), (0.7, 0.05, "Low"), (0.9, 0.04, "Low"),
    (1, 0, "Low"), (1, 0.051, "Medium"), (1, 0.081, "High"), (1, 1, "Unacceptable"),
])
def test_risk_uses_success_probability_and_loss_if_failed(success, loss, level):
    assert holdings_risk({"probability": success, "severity": loss}) == {
        "risk_level": level, "success_probability": success, "loss_fraction_if_failed": loss,
    }


@pytest.mark.parametrize("field", ["probability", "severity"])
def test_invalid_risk_inputs_do_not_produce_a_grade(field):
    for bad in (None, True, "60%", -0.01, 1.01, float("inf"), float("nan")):
        with pytest.raises(ValueError, match=field):
            holdings_risk({"probability": 0.6, "severity": 0.04, field: bad})


def test_backfill_retries_bad_data_and_ignores_future_bars(tmp_path, bars):
    db_path = str(tmp_path / "ledger.db")
    record_snapshot_events(
        completed_at="2026-01-05T15:00:00+08:00", pool_version="v1",
        engine_name="sample", engine_sha256="abc", quality={"quality_passed": True},
        results=[{"code": "600001.SH", "close": 10}], phase="closing", top_n=0, db_path=db_path,
    )
    source = Mock(return_value=bars.assign(amount="bad"))
    assert backfill_due(db_path, as_of=date(2026, 1, 8), fetch_daily=source)["failed"] == 1
    with connect(db_path) as db:
        row = db.execute("SELECT * FROM signal_outcomes").fetchone()
        assert row["status"] == "pending" and row["net_return"] is None and "amount" in row["error"]
    source.return_value = bars
    assert backfill_due(db_path, as_of=date(2026, 1, 8), fetch_daily=source)["updated"] == 1
    with connect(db_path) as db:
        row = db.execute("SELECT * FROM signal_outcomes").fetchone()
        assert row["status"] == "partial" and row["error"] is None
        assert row["return_3d"] == pytest.approx(4.0) and row["return_5d"] is None
