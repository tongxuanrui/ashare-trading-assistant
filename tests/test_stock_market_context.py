"""Cover market regime explanations without querying live quotes."""

import json
from pathlib import Path

import pytest

from ashare_assistant.market_context import market_context
from core.strategy_adjuster import adjust_strategy_weights


@pytest.fixture
def market():
    path = Path(__file__).resolve().parents[1] / "examples" / "market_snapshot.json"
    return json.loads(path.read_text(encoding="utf-8"))["market"]


@pytest.mark.parametrize(("change", "up", "down", "volatility", "state"), [
    (1.3, 75, 12, 1.1, "trend_up"),
    (-1.3, 25, 12, 1.1, "trend_down"),
    (0.0, 40, 10, 1.1, "consolidation"),
    (0.0, 40, 10, 2.2, "reversal"),
    (-2.0, 10, 75, 1.1, "panic"),
    (2.0, 110, 5, 1.1, "euphoria"),
])
def test_weights_explain_the_core_rules(change, up, down, volatility, state):
    advancing = 3500 if change > 0 else 1000 if change < 0 else 2250
    snapshot = {
        "index_sh": {"change_pct": change}, "volatility": volatility,
        "market_breadth": {"up": advancing, "down": 4500 - advancing,
                           "limit_up": up, "limit_down": down},
    }
    result = market_context(snapshot)
    assert result["status"] == "ok" and result["state"] == state
    rows = result["weights"]
    assert {r["key"]: r["adjusted"] for r in rows} == adjust_strategy_weights(state, result["rule_score"])
    assert all(r["name"] and r["base"] > 0 and result["state_name"] in r["reason"] for r in rows)
    assert str(advancing) in result["reason"]


def test_base_is_a_preset_not_the_previous_snapshot(market):
    initial = market_context(market)
    row = next(r for r in initial["weights"] if r["key"] == "breakout_volume")
    assert row["base"] == 1.0 and row["adjusted"] == 1.38
    assert market_context({**market, "volatility": 3.0})["state"] == "reversal"
    assert market_context(market) == initial


@pytest.mark.parametrize("bad", [
    None, {}, {"index_sh": {"change_pct": True}}, {"volatility": -1},
    {"volatility": float("nan")}, {"volatility": float("inf")},
    {"market_breadth": {"up": 4012, "down": 988}},
    {"market_breadth": {"up": 0, "down": 0, "limit_up": 0, "limit_down": 0}},
    {"market_breadth": {"up": 10, "down": 1000, "limit_up": 15, "limit_down": 12}},
])
def test_incomplete_snapshot_never_inherits_weights(market, bad):
    assert market_context(market)["weights"]
    result = market_context({**market, **bad} if bad else bad)
    assert result["status"] == "insufficient" and result["state"] == "unknown"
    assert result["rule_score"] is None and result["weights"] == []
    assert result["reason"]
    json.dumps(result, allow_nan=False)
