"""Team decisions stay independent of the base report, follow-up data and trades."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from ashare_assistant.stock import build_stock_report
from examples.team_screen import sample_reports, team_screen


@pytest.fixture
def snapshot():
    path = Path(__file__).resolve().parents[1] / "examples" / "stock.json"
    stock = json.loads(path.read_text(encoding="utf-8"))
    stock["intraday"]["net_5m"] = 5_000_000
    return stock


def check(snapshot, industry=3.0):
    report = build_stock_report(snapshot)
    before = deepcopy(report)
    result = team_screen(report, {(snapshot["date"], snapshot["code"]): industry})
    assert report == before
    return result


def test_same_base_result_can_have_different_team_decisions():
    first, second, third = [row for _, row in sample_reports()]
    assert {r["base_result"] for r in (first, second, third)} == {"符合 AB 条件"}
    assert first["checks"] == {"跑赢所属行业": True, "尾盘十分钟净买入": False}
    assert third["checks"] == {"跑赢所属行业": False, "尾盘十分钟净买入": True}
    assert first["team_result"] == third["team_result"] == "仅通过初筛"
    assert second["team_result"] == "进入团队名单"
    assert second["review"] == "证据待补"


def test_base_history_warning_survives_team_selection(snapshot):
    result = check(snapshot)
    assert result["team_result"] == "进入团队名单"
    assert result["base_version"] != result["team_version"]
    assert result["review"] == "优先复核"


def test_cannot_promote_a_watch_or_incomplete_base_case(snapshot):
    snapshot["history"][0]["large_net"] = -2_000_000
    assert check(snapshot)["team_result"] == "未通过初筛"
    snapshot["history"][0]["large_net"] = None
    assert check(snapshot)["team_result"] == "待补数据"


def test_benchmark_must_match_date_and_stock_and_both_inputs_must_be_positive_gaps(snapshot):
    report = build_stock_report(snapshot)
    wrong = {("2026-01-09", snapshot["code"]): 2, (snapshot["date"], "999999"): 2}
    assert team_screen(report, wrong)["team_result"] == "待补数据"
    assert check(snapshot, snapshot["change_pct"])["team_result"] == "仅通过初筛"
    snapshot["intraday"]["net_5m"] = 4_000_000
    assert check(snapshot)["team_result"] == "仅通过初筛"
    snapshot["intraday"]["age_seconds"] = 200
    assert check(snapshot)["team_result"] == "待补数据"


@pytest.mark.parametrize("bad", [True, "3%", float("nan"), float("inf"), -101])
def test_invalid_industry_observation(snapshot, bad):
    with pytest.raises(ValueError, match="行业涨跌幅"):
        check(snapshot, bad)


@pytest.mark.parametrize("change", [{"status": "insufficient"}, {"net_5m": None}, {"net_prev_5m": None}])
def test_stale_total_in_a_partial_report_does_not_promote(snapshot, change):
    report = build_stock_report(snapshot)
    report["flow"].update(change)
    result = team_screen(report, {(snapshot["date"], snapshot["code"]): 3})
    assert result["team_result"] == "待补数据"
    assert result["checks"]["尾盘十分钟净买入"] is None


@pytest.mark.parametrize("total", [True, float("nan"), float("inf"), 0.001, 1000001])
def test_imported_ten_minute_total_cannot_override_two_periods(snapshot, total):
    report = build_stock_report(snapshot)
    report["flow"]["net_10m"] = total
    with pytest.raises(ValueError, match="尾盘净额"):
        team_screen(report, {(snapshot["date"], snapshot["code"]): 3})


def test_imported_candidate_must_retain_the_four_passing_checks(snapshot):
    report = build_stock_report(snapshot)
    report["selection"]["checks"][2]["passed"] = None
    with pytest.raises(ValueError, match="初筛"):
        team_screen(report, {(snapshot["date"], snapshot["code"]): 3})


def test_yesterdays_candidate_cannot_be_reused_with_todays_benchmark(snapshot):
    report = build_stock_report(snapshot)
    report["stock"]["date"] = "2026-01-09"
    with pytest.raises(ValueError, match="报告日"):
        team_screen(report, {("2026-01-09", snapshot["code"]): 3})


@pytest.mark.parametrize("field", ["dates", "checks"])
def test_copying_one_piece_of_evidence_cannot_promote_a_candidate(snapshot, field):
    report = build_stock_report(snapshot)
    evidence = report["selection"][field]
    report["selection"][field] = [evidence[-1]] * len(evidence)
    with pytest.raises(ValueError, match="初筛"):
        team_screen(report, {(snapshot["date"], snapshot["code"]): 3})
