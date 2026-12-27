"""Exercise the offline report end to end. No account or market feed needed."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ashare_assistant.stock import build_stock_report
from ashare_assistant.stock_report import render_stock


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "stock.json"


@pytest.fixture
def snapshot():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_previous_outcome_cannot_mix_synthetic_and_real_signals(snapshot):
    snapshot["previous_signals"][0]["synthetic"] = False
    with pytest.raises(ValueError, match="synthetic"):
        build_stock_report(snapshot)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e500"])
def test_nonfinite_json_numbers_rejected_even_in_optional_metadata(tmp_path, value):
    from ashare_assistant.__main__ import read_json

    source = tmp_path / "invalid.json"
    source.write_text('{"extra": ' + value + '}', encoding="utf-8")
    with pytest.raises(ValueError, match="finite"):
        read_json(source)


def test_report_explains_conflicts_without_side_effects(snapshot):
    original = deepcopy(snapshot)
    result = build_stock_report(snapshot)
    assert snapshot == original
    assert result["schema"] == "stock-review-v1"
    assert result["selection"]["status"] == "candidate"
    assert [c["passed"] for c in result["selection"]["checks"]] == [True] * 4
    assert result["review"]["priority"] == "优先复核"
    assert len(result["review"]["reasons"]) == 2
    assert result["history"]["pending"] == 1
    assert result["history"]["streak"] == 2
    assert result["flow"]["net_5m"] == 2_000_000
    assert result["flow"]["net_10m"] == -2_000_000
    assert result["flow"]["label"] == "主力共振买入"
    assert result["flow"]["rest_net"] == -2_000_000
    assert result["market"]["state"] == "trend_up"
    before = deepcopy(result)
    html = render_stock(result)
    assert html == render_stock(result) and result == before
    for text in ("-1.00%", "-3.00%", "放量突破", "1.00 → 1.38", "优先复核", "虚构样本"):
        assert text in html
    assert "<script" not in html and "https://" not in html


def test_prior_outcomes_and_market_weights_are_independent(snapshot):
    snapshot["intraday"]["net_5m"] = 5_000_000
    original = build_stock_report(snapshot)
    assert original["flow"]["status"] == "checked"
    assert original["review"]["priority"] == "优先复核"
    snapshot["previous_signals"][2]["third_close"] = 10.5
    adjusted = build_stock_report(snapshot)
    assert adjusted["review"]["priority"] == "证据待补"
    assert adjusted["market"] == original["market"]
    snapshot["market"]["index_sh"]["change_pct"] = -2
    snapshot["market"]["market_breadth"].update(up=1000, down=3500, limit_up=10, limit_down=75)
    stressed = build_stock_report(snapshot)
    assert stressed["market"]["state"] == "panic"
    assert stressed["market"]["weights"] != original["market"]["weights"]
    assert stressed["selection"] == adjusted["selection"] == original["selection"]
    assert stressed["history"] == adjusted["history"]


def test_distribution_and_price_volume_are_separate_checks(snapshot):
    snapshot["ma20"] = 9.5
    snapshot["price_volume"].update(net_mf=-15_000_000, vol_ratio=0.4)
    snapshot["intraday"].update(buy_amount=40_000_000, sell_amount=60_000_000,
                                big_buy=12_000_000, big_sell=20_000_000)
    result = build_stock_report(snapshot)
    assert result["flow"]["label"] == "诱多出货"
    assert any("R-K10" in line for line in result["flow"]["flags"])
    assert result["price_volume"]["flags"][0] == "诱多警告"
    assert result["price_volume"]["flags"][1].startswith("高位缩量")
    snapshot["intraday"]["big_buy"] = 28_000_000
    changed = build_stock_report(snapshot)
    assert changed["flow"]["label"] == "洗盘吸筹"
    assert changed["price_volume"] == result["price_volume"]
    assert changed["selection"]["status"] == "candidate"
    assert changed["selection"]["position_tier"] == "expanded"


def test_exact_eight_percent_above_average_does_not_trigger_a_warning(snapshot):
    snapshot.update(close=10.8, ma20=10, change_pct=-5)
    snapshot["price_volume"]["vol_ratio"] = 0.4
    assert not build_stock_report(snapshot)["price_volume"]["flags"]
    snapshot["close"] = 10.9
    label = build_stock_report(snapshot)["price_volume"]["flags"][0]
    assert "高位缩量" in label and "拉涨" not in label


def test_order_ratios_use_the_same_precision_as_the_live_context(snapshot):
    snapshot["intraday"].update(order_ratio=1.201, buy_amount=7_999_000, sell_amount=10_000_000,
                                big_buy=5_000_000, big_sell=6_000_000)
    assert not any("R-K10" in line for line in build_stock_report(snapshot)["flow"]["flags"])


@pytest.mark.parametrize("change", [
    {"age_seconds": 91}, {"trans_count": 49, "direction_valid_count": 49},
    {"direction_valid_count": 0}, {"direction_mismatch_count": 1},
    {"net_5m": None}, {"window_scope": "recent"},
])
def test_unreliable_intraday_flow_is_withheld(snapshot, change):
    snapshot["intraday"].update(change)
    result = build_stock_report(snapshot)
    assert result["flow"]["status"] == "insufficient"
    assert "label" not in result["flow"]
    assert result["selection"]["status"] == "candidate"
    assert result["review"]["missing"]
    assert "缺少可靠" in render_stock(result)


def test_optional_evidence_is_not_imputed(snapshot):
    for key in ("market", "intraday", "previous_signals", "price_volume"):
        del snapshot[key]
    snapshot["history"] = []
    result = build_stock_report(snapshot)
    assert result["review"]["priority"] == "证据待补"
    assert result["selection"]["status"] == "insufficient"
    assert result["market"]["weights"] == [] and result["history"]["total"] == 0
    assert "没有已到期" in render_stock(result)


@pytest.mark.parametrize("section,key,value", [
    (None, "code", 123456), (None, "change_pct", True), (None, "synthetic", 1),
    (None, "date", "20260108"), (None, "ma20", 0), (None, "close", float("nan")),
    ("intraday", "net_5m", 0.001), ("intraday", "big_buy", 1),
    ("intraday", "big_sell", 99_000_000), ("intraday", "big_buy", 500_000),
    ("intraday", "net_prev_5m", -60_000_000), ("intraday", "direction_valid_count", 1001),
    ("intraday", "date", "2026-01-09"), ("market", "date", "2026-01-09"),
    ("price_volume", "date", "2026-01-09"), ("price_volume", "vol_ratio", -1),
])
def test_inconsistent_input_rejected(snapshot, section, key, value):
    target = snapshot[section] if section else snapshot
    target[key] = value
    with pytest.raises(ValueError):
        build_stock_report(snapshot)


def test_history_gaps_need_supplied_sessions(snapshot):
    snapshot["history"][0]["date"] = "2026-01-05"
    with pytest.raises(ValueError, match="sessions"):
        build_stock_report(snapshot)
    snapshot["sessions"] = [row["date"] for row in snapshot["history"]]
    assert build_stock_report(snapshot)["selection"]["dates"] == snapshot["sessions"]
    snapshot["sessions"][0] = "2026-01-04"
    with pytest.raises(ValueError, match="sessions"):
        build_stock_report(snapshot)


@pytest.mark.parametrize("path,key,bad", [
    (("history", 0), "code", "999999"),
    (("history", 2), "version", "other-version"),
    (("intraday",), "code", "999999"),
    (("price_volume",), "code", "999999"),
    (("intraday",), "synthetic", False),
    (("market",), "synthetic", 1),
    (("market", "index_sh"), "date", "2026-01-09"),
    (("market", "market_breadth"), "date", "2026-01-07"),
])
def test_joined_feed_cannot_override_the_snapshot_identity(snapshot, path, key, bad):
    part = snapshot
    for field in path:
        part = part[field]
    part[key] = snapshot[key]
    assert build_stock_report(snapshot)["selection"]["status"] == "candidate"
    part[key] = bad
    with pytest.raises(ValueError, match=key):
        build_stock_report(snapshot)


def test_explicit_holiday_gap_cannot_move_a_third_close_into_the_past(snapshot):
    snapshot["history"][0]["date"] = "2026-01-05"
    snapshot["sessions"] = ["2026-01-05", "2026-01-07", "2026-01-08"]
    latest = snapshot["previous_signals"][2]
    latest.update(signal_date="2026-01-05", known_on="2026-01-08")
    with pytest.raises(ValueError, match="sessions"):
        build_stock_report(snapshot)
    latest["known_on"] = "2026-01-09"
    result = build_stock_report(snapshot)
    assert result["history"]["pending"] == 2
    assert result["history"]["total"] == 2


def test_previous_close_needs_three_sessions_by_knowledge_date_not_report_date(snapshot):
    snapshot["history"][0]["date"] = "2026-01-05"
    snapshot["sessions"] = ["2026-01-05", "2026-01-07", "2026-01-08"]
    signal = snapshot["previous_signals"][2]
    signal.update(signal_date="2026-01-02", known_on="2026-01-07")
    with pytest.raises(ValueError, match="known_on.*sessions"):
        build_stock_report(snapshot)
    signal["known_on"] = "2026-01-08"
    assert build_stock_report(snapshot)["history"]["total"] == 3
    # One possible weekday before the explicit calendar plus the first two sessions.
    signal.update(signal_date="2026-01-01", known_on="2026-01-07")
    assert build_stock_report(snapshot)["history"]["total"] == 3


@pytest.mark.parametrize("path", [(), ("history", 1), ("intraday",), ("price_volume",), ("previous_signals", 0)])
def test_supplied_ts_code_cannot_contradict_six_digit_code(snapshot, path):
    part = snapshot
    for key in path:
        part = part[key]
    part["ts_code"] = "000000.SZ"
    assert build_stock_report(snapshot)["selection"]["status"] == "candidate"
    part["ts_code"] = "600001.SH"
    with pytest.raises(ValueError, match="ts_code"):
        build_stock_report(snapshot)


@pytest.mark.parametrize("key", ["vol_ratio", "net_mf"])
def test_partial_optional_price_data_is_a_gap_not_a_clean_result(snapshot, key):
    snapshot["price_volume"][key] = None
    report = build_stock_report(snapshot)
    assert report["price_volume"]["status"] == "insufficient"
    assert report["price_volume"]["missing"][0] in report["review"]["missing"]
    assert report["selection"]["status"] == "candidate"


@pytest.mark.parametrize("buy,sell,large", [
    (900_000, 4_000_000, 850_000), (5_000_000, 900_000, -850_000),
    (1_100_000, 0, 1_000_000), (0, 1_100_000, -1_000_000),
])
def test_million_trade_net_must_be_possible_within_300k_totals(snapshot, buy, sell, large):
    snapshot["history"][-1]["large_net"] = large
    snapshot["intraday"].update(big_buy=buy, big_sell=sell)
    with pytest.raises(ValueError, match="百万大单"):
        build_stock_report(snapshot)


def test_million_trade_net_can_be_small_if_both_sides_traded(snapshot):
    snapshot["history"][-1]["large_net"] = 0.01
    snapshot["intraday"].update(big_buy=1_300_000.01, big_sell=1_000_000)
    report = build_stock_report(snapshot)
    assert report["flow"]["large_net"] == 300_000.01


def test_direction_conflicts_are_a_subset_of_the_checked_prints(snapshot):
    snapshot["intraday"].update(direction_valid_count=7, direction_mismatch_count=8)
    with pytest.raises(ValueError, match="方向冲突"):
        build_stock_report(snapshot)


def test_cent_precision_in_large_balances(snapshot):
    snapshot["intraday"].update(buy_amount=60_000_000_000_000.02, sell_amount=60_000_000_000_000.01)
    assert build_stock_report(snapshot)["flow"]["net"] == 0.01
    snapshot["intraday"]["net_5m"] = 2**46
    with pytest.raises(ValueError, match="精确到分"):
        build_stock_report(snapshot)


def test_escape_supplied_labels(snapshot):
    snapshot.update(name="<script>alert(1)</script>", version='a & b')
    page = render_stock(build_stock_report(snapshot))
    assert "<script>" not in page and "&lt;script&gt;" in page and "a &amp; b" in page


def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "ashare_assistant", "stock", *args],
                          cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"},
                          capture_output=True, encoding="utf-8", timeout=45)


def test_cli_json_and_html_agree(tmp_path):
    result = run_cli("--input", EXAMPLE)
    assert result.returncode == 0, result.stderr
    report = tmp_path / "我的报告" / "示例.html"
    saved = run_cli("--input", EXAMPLE, "--html", report)
    assert saved.returncode == 0, saved.stderr
    assert report.read_text(encoding="utf-8") == render_stock(json.loads(result.stdout))


def test_cli_rejects_duplicate_keys_and_protects_input(tmp_path):
    source = tmp_path / "in.html"
    source.write_bytes(EXAMPLE.read_bytes())
    assert run_cli("--input", source, "--html", source).returncode == 2
    assert source.read_bytes() == EXAMPLE.read_bytes()
    source.write_text('{"code":"000000","code":"111111"}', encoding="utf-8")
    rejected = run_cli("--input", source)
    assert rejected.returncode == 2 and "duplicate" in rejected.stderr.lower()
