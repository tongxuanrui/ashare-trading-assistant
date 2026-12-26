"""Explain the existing market-based research weights for one snapshot."""

from __future__ import annotations


def _incomplete(reason: str) -> dict:
    return {
        "status": "insufficient",
        "state": "unknown",
        "state_name": "状态不明",
        "rule_score": None,
        "reason": reason,
        "weights": [],
        "note": "盘面数据不足，本次不计算策略权重。",
    }


def market_context(market: dict | None) -> dict:
    """Return base and adjusted weights without updating a strategy or account."""
    if market is None:
        return _incomplete("未提供与个股同一时点的市场快照。")

    from core.market_state import MarketStateDetector, detect_market_state
    from core.strategy_adjuster import get_adjuster

    state, score, details = detect_market_state(market)
    if state == "unknown":
        error = details.get("error", "")
        if "index_sh" in error:
            return _incomplete("请核对上证指数涨跌幅，单位为百分比。")
        if "volatility" in error:
            return _incomplete("请提供有效的非负市场波动率。")
        return _incomplete("请核对上涨、下跌、涨停和跌停家数，不能缺项、相互矛盾或全部为零。")

    breadth = market["market_breadth"]
    state_name = MarketStateDetector.STATES[state]
    reason = (
        f"上证指数 {market['index_sh']['change_pct']:+g}%，"
        f"上涨 {breadth['up']} 家，下跌 {breadth['down']} 家，"
        f"涨停 {breadth['limit_up']} 家，跌停 {breadth['limit_down']} 家，"
        f"市场波动率 {market['volatility']:g}。"
    )
    adjuster = get_adjuster()
    weights = []
    for key, weight in adjuster.adjust_weights(state, score).items():
        strategy = adjuster.strategies[key]
        if state in strategy.suitable_states:
            fit = "该策略适合这类盘面，额外加权"
        elif state in strategy.unsuitable_states:
            fit = "该策略与这类盘面匹配度低，额外降权"
        else:
            fit = "该策略没有额外加减权重"
        factor = details["weights"].get(key, 1.0)
        weights.append({
            "key": key,
            "name": strategy.name,
            "base": strategy.base_weight,
            "adjusted": weight,
            "reason": f"{state_name}下盘面系数为 {factor:g} 倍，{fit}。",
        })
    return {
        "status": "ok",
        "state": state,
        "state_name": state_name,
        "rule_score": score,
        "reason": reason,
        "weights": weights,
        "note": (
            "从预设权重出发，先看盘面和策略是否匹配，再按规则评分统一调整。"
            "评分越低，整体权重越保守。权重仅供研究，不代表仓位或胜率，也不改变个股入选条件。"
        ),
    }
