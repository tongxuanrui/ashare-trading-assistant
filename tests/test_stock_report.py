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
