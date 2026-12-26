"""The guide compares independent observations, with no real quotes or orders."""

from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from examples import flow_review as flow


@pytest.mark.parametrize("ratio, pull, candidate, high_volume, drop", [
    (0.02, -1.0, True, False, False),
    (0.04, -1.0, True, True, False),
    (0.04, -3.5, False, True, True),
])
def test_auction_candidate_and_risk_are_independent(monkeypatch, ratio, pull, candidate, high_volume, drop):
    from youzi import risk_scan
    from youzi.tactics.engine import t1_weak2strong

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE break_board_history(trade_date, code, name, open_times);
        CREATE TABLE limit_up_history(trade_date, code, name, open_times, board_num);
        CREATE TABLE board_micro(trade_date, code, seal_decay, late_reseal);
        CREATE TABLE emotion_cycle_daily(trade_date, stage);
        CREATE TABLE auction_daily(trade_date, code, gap_pct, pull_pct, auc_ratio, open_px);
        INSERT INTO break_board_history VALUES ('2026-01-05', '000000', '示例甲', 1);
    """)
    conn.execute("INSERT INTO auction_daily VALUES ('2026-01-06', '000000', 4, ?, ?, 10.4)", (pull, ratio))
    selected = t1_weak2strong(conn, "2026-01-05", "2026-01-06")
    monkeypatch.setattr(risk_scan, "get_conn", lambda: conn)
    monkeypatch.setattr(risk_scan, "_watch_universe", lambda: {})
    warnings = risk_scan.scan("2026-01-06", morning=True)
    assert bool(selected) == candidate
    assert ("爆量高开" in warnings) == high_volume
    assert ("竞价诱多" in warnings) == drop


def test_quiet_stock_strict_boundary_and_order_warning():
    assert flow.quiet_market(2_000_000) == ("A", False)
    assert flow.quiet_market(1_000_000) == ("B", False)
    verdict = flow.check_order_flow(0.7)
    assert "R-K10" in verdict["vetoed_by"]
    assert verdict["final_action"] == "allow" and verdict["observe_only"]
    assert "R-K10" not in flow.check_order_flow(0.8)["vetoed_by"]


@pytest.mark.parametrize("net, expected", [
    (2_000_000, ["five_minute_confirmation"]),
    (4_000_000, ["five_minute_confirmation"]),
    (5_000_000, []),
])
def test_net_buying_can_still_leave_a_shortfall(net, expected):
    data, failures = flow.check_recovery(net)
    assert data["net_prev_5m"] == -4_000_000
    assert failures == expected


def test_net_buying_cannot_clear_invalid_inputs():
    assert "l2_stale" in flow.check_recovery(5_000_000, age=91)[1]
    assert "bs_order_direction_mismatch" in flow.check_recovery(5_000_000, conflicts=1)[1]


def test_identical_end_prices_different_lows_and_missing_data():
    for low, expected in [(9.96, -0.4), (9.40, -6.0)]:
        observed = flow.price_path(low)
        assert observed["status"] == "COMPLETE"
        assert not observed["forward_sample_eligible"]
        metrics = observed["metrics"]
        assert metrics["next_open_path_mae_pct"] == pytest.approx(expected)
        assert metrics["next_open_to_target_close_observation_pct"] == pytest.approx(2.0)
        assert not metrics["tradability_or_fill_verified"]
    missing = flow.price_path(9.40, missing_day="2026-01-07")
    assert missing["status"] == "BLOCKED" and not missing["metrics"]


def test_offline_report_matches_documented_comparisons(tmp_path):
    target = tmp_path / "新报告" / "review.html"
    output = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "examples.flow_review", "--html", str(target)],
        cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True,
        encoding="utf-8", timeout=35,
    )
    report = target.read_text(encoding="utf-8")
    for text in ("主力承接抛压", "价跌主力吃", "诱多出货", "洗盘吸筹", "-6.0%", "-0.4%", "+2.0%"):
        assert text in output.stdout and text in report
    assert report.count("<details") == 4 and "<script" not in report
    assert "虚构数据" in report and "$windows" not in report
