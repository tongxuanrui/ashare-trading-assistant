"""Check the opening walkthrough against the research modules and time boundaries."""

import json
import subprocess
import sys

import pytest

from examples.opening_review import demo, observe_price, review_open
from youzi.emotion.cycle_dashboard import classify_stage
from youzi.risk_scan import auction_warnings
from youzi.scanner.leader import rank_by_theme


def test_walkthrough_uses_only_the_standard_library():
    text = subprocess.check_output(
        [sys.executable, "-B", "-S", "-X", "utf8", "-m", "examples.opening_review"],
        encoding="utf-8",
    )
    result = json.loads(text)
    assert result == demo() and result["synthetic"]
    contexts = result["previous_session_comparison"]
    assert [item["stage"] for item in contexts] == ["发酵", "退潮"]
    assert [item["limit_up_count"] for item in contexts] == [40, 40]
    early = result["auction_0926"]
    assert early["gap_pct"] == 4 and early["pull_pct"] == -3.7
    assert early["warnings"] == {"price_fade": True, "heavy_volume": True}
    assert result["snapshot_1000"] == {"price": 10.1, "vs_previous_close_pct": 1, "vs_open_pct": -2.88}
    assert result["close_1500"]["vs_open_pct"] == -4.81


@pytest.mark.parametrize("gap, pull, share, fade, heavy", [
    (2, -4, .04, False, False), (4, -3, .03, False, False),
    (4, -3.01, .03, True, False), (4, -1, .0301, False, True),
    (4, None, .04, None, True), (4, -4, None, True, None), (None, -4, .04, None, None),
])
def test_auction_thresholds_and_unknowns(gap, pull, share, fade, heavy):
    assert auction_warnings(gap, pull, share) == {"price_fade": fade, "heavy_volume": heavy}


def test_missing_auction_evidence_is_not_a_clean_bill_of_health():
    observation = review_open(10, 10.4, None, None)
    assert observation["warnings"] == {"price_fade": None, "heavy_volume": None}
    assert observe_price(10, 10.4, 10.6)["vs_open_pct"] > 0
    assert observe_price(10, 10.4, 10.1)["vs_open_pct"] < 0
    assert observation == review_open(10, 10.4, None, None)


@pytest.mark.parametrize("invalid", [True, 0, -1, float("nan"), float("inf")])
def test_bad_prices_are_rejected(invalid):
    with pytest.raises(ValueError):
        observe_price(10, invalid, 10.1)
    with pytest.raises(ValueError):
        review_open(10, 10.4, invalid, .04)


@pytest.mark.parametrize("rate, highest, average, count, expected", [
    (None, 3, .01, 40, "数据不足"), (.5, 3, None, 40, "数据不足"),
    (.20, 2, -.01, 19, "冰点"), (.25, 4, .03, 40, "退潮"),
    (.45, 3, .01, 40, "发酵"), (.50, 4, .03, 40, "高潮"),
    (.30, 2, .01, 40, "启动"), (.30, 2, -.01, 40, "震荡"),
])
def test_stage_priority(rate, highest, average, count, expected):
    snapshot = dict(promotion_rate=rate, max_height=highest, money_effect=average, limit_up_count=count)
    for break_rate in (.1, .5):
        assert classify_stage(dict(snapshot, break_rate=break_rate))[0] == expected


def test_leader_rank_is_within_theme():
    common = dict(board_num=2, seal_amount=100_000_000, open_times=0, first_time="09:31:00")
    groups = rank_by_theme([
        dict(common, code="000000", theme="甲", open_times=2),
        dict(common, code="000001", theme="甲"),
        dict(common, code="000002", theme="乙"),
    ])
    assert [r["code"] for r in groups["甲"]] == ["000001", "000000"]
    assert groups["乙"][0]["leader_rank"] == 1
