"""Check the single-stock reading against confirmed and early observation rules."""

import pytest

from ashare_assistant.selection import evaluate_selection


def sample(*, scores=(61, 63, 66), daily=(400, -100, 300), large=(200, -100, 400),
           close=10.4, ma20=10.2, change=4):
    rows = [
        {"date": f"2026-01-0{i}", "score": score, "daily_net": net, "large_net": big}
        for i, (score, net, big) in enumerate(zip(scores, daily, large, strict=True), start=6)
    ]
    return {"date": "2026-01-08", "history": rows, "close": close, "ma20": ma20, "change_pct": change}


def test_explains_each_candidate_gate_without_claiming_publication():
    report = evaluate_selection(sample(scores=(59.5, 59.5, 60)))
    assert report["status"] == "candidate" and report["label"] == "符合 AB 条件"
    assert report["observation_path"] is None and report["position_tier"] == "core"
    scores, price, daily, large = report["checks"]
    assert all(row["passed"] is True for row in report["checks"])
    assert "59.5 → 59.5 → 60" in scores["detail"]
    assert "+1.96%" in price["detail"]
    assert "+600.00 元" in daily["detail"] and "+500.00 元" in large["detail"]


@pytest.mark.parametrize("close, change, expected", [
    (10.5, 5, "core"), (9.5, -5, "core"),
    (11, 5, "expanded"), (9, -5, "expanded"),
    (11.01, 1, None), (8.99, -1, None), (10, 5.01, None),
])
def test_price_limits_cannot_be_bypassed_by_three_other_passes(close, change, expected):
    report = evaluate_selection(sample(close=close, ma20=10, change=change))
    assert report["position_tier"] == expected
    assert report["status"] == ("candidate" if expected else "excluded")
    if expected is None:
        assert "价格位置" in report["reason"]


@pytest.mark.parametrize("scores, large, status, path", [
    ((55, 56, 59.9), (2, 1, 1), "excluded", None),  # below the floor
    ((61, 61, 61), (2, 1, 1), "excluded", None),    # no net gain
    ((68, 60, 64.99), (2, 1, 1), "excluded", None),  # three gates but insufficient turn
    ((68, 60, 65), (2, 1, 1), "watch", "near_ab_3of4"),
    ((68, 60, 65), (-2, -1, 1), "watch", "turn_plus_flow"),
    ((61, 63, 66), (-4, 1, -2), "watch", "near_ab_3of4"),
])
def test_score_floor_and_distinct_observation_paths(scores, large, status, path):
    report = evaluate_selection(sample(scores=scores, large=large))
    assert report["status"] == status
    assert report["observation_path"] == path
    assert all(check["passed"] or check["name"] in report["reason"] for check in report["checks"])


@pytest.mark.parametrize("values", [(0.1, 0.2, -0.3), (0, 0, 5), (-1, 0, 0)])
def test_both_flows_require_positive_total_and_two_positive_days(values):
    report = evaluate_selection(sample(daily=values, large=values))
    assert report["status"] == "excluded"
    assert [row["passed"] for row in report["checks"]] == [True, True, False, False]


@pytest.mark.parametrize("field, index", [("score", 0), ("daily_net", 2), ("large_net", 3)])
def test_missing_field_remains_unknown_even_if_other_three_gates_pass(field, index):
    snapshot = sample()
    snapshot["history"][1][field] = None
    report = evaluate_selection(snapshot)
    assert report["status"] == "insufficient" and report["observation_path"] is None
    assert report["checks"][index]["passed"] is None
    assert "2026-01-07" in report["checks"][index]["detail"]
    assert sum(item["passed"] is True for item in report["checks"]) == 3


@pytest.mark.parametrize("count", [0, 1, 2])
def test_short_history_retains_independent_price_evidence(count):
    snapshot = sample()
    snapshot["history"] = snapshot["history"][3 - count:]
    result = evaluate_selection(snapshot)
    assert result["status"] == "insufficient"
    assert [r["passed"] for r in result["checks"]] == [None, True, None, None]


def test_stale_and_duplicate_dates_do_not_generate_a_candidate():
    stale = sample()
    stale["date"] = "2026-01-09"
    duplicate = sample()
    duplicate["history"][0]["date"] = duplicate["history"][1]["date"]
    for invalid in (stale, duplicate):
        assert evaluate_selection(invalid)["status"] == "insufficient"


def test_large_order_amount_in_yuan_is_formatted_separately_from_size_cutoff():
    report = evaluate_selection(sample(large=(2_000_000, -1_000_000, 4_000_000)))
    assert "100 万元" in report["checks"][3]["detail"]
    assert "+500.00 万元" in report["checks"][3]["detail"]
