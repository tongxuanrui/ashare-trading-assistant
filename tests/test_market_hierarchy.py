from core.market_hierarchy import classify_market, classify_sector, classify_stock


def test_market_bottoming_requires_improvement_not_one_green_stock():
    result = classify_market([
        {"trade_date": "2026-07-01", "advance_ratio": .20,
         "positive_flow_ratio": .25, "median_pct_chg": -2.0},
        {"trade_date": "2026-07-02", "advance_ratio": .48,
         "positive_flow_ratio": .48, "median_pct_chg": .1},
    ])
    assert result["regime"] == "bottoming_attempt"


def test_sector_mainline_needs_breadth_persistence_and_leader():
    result = classify_sector({
        "sector_rank": 2, "positive_member_ratio": .64,
        "big_net_ratio": .02, "inflow_days_3d": 3, "inflow_days_5d": 4,
        "rank_change_3d": 3, "top3_concentration": .40,
        "leader_relative_strength": .03, "rotation_score": 60,
        "coverage_ratio": 1, "data_member_count": 30,
    }, 30)
    assert result["regime"] == "persistent_leadership"


def test_missing_v52_history_is_its_own_lane_not_bearish():
    result = classify_stock({"v52_days": 0, "flow_days_positive": 4})
    assert result["lane"] == "history_pending"
    assert result["observation_status"] == "PENDING_HISTORY"


def test_stock_lanes_do_not_require_every_layer_as_hard_gate():
    result = classify_stock({
        "v52_days": 5, "v52_score": 72, "v52_slope": .2,
        "pma20": 7, "flow_days_positive": 3,
        "big_flow_days_positive": 2, "sector_regime": "mixed",
    })
    assert result["lane"] == "v52_rising"
