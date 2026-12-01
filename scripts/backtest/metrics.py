"""回测指标计算"""
import math


def calculate_metrics(trades: list) -> dict:
    """从交易记录计算各项回测指标"""
    if not trades:
        return {
            "total_signals": 0, "win_rate": 0, "avg_return": 0,
            "avg_win": 0, "avg_loss": 0, "profit_loss_ratio": 0,
            "max_drawdown": 0, "total_return": 0, "market_return": 0,
            "excess_return": 0, "sharpe_ratio": 0,
        }

    returns = [t["return_pct"] for t in trades]
    market_returns = [t["market_return"] for t in trades]
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r <= 0]

    total_signals = len(trades)
    win_rate = len(wins) / total_signals * 100 if total_signals else 0
    avg_return = sum(returns) / total_signals
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = sum(losses) / len(losses) if losses else 0
    profit_loss_ratio = abs(avg_win / avg_loss) if avg_loss != 0 else float("inf")

    # 最大回撤：模拟累计净值曲线
    cumulative = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in returns:
        cumulative *= (1 + r / 100)
        if cumulative > peak:
            peak = cumulative
        dd = (cumulative - peak) / peak * 100
        if dd < max_dd:
            max_dd = dd

    total_return = (cumulative - 1) * 100
    market_cum = 1.0
    for mr in market_returns:
        market_cum *= (1 + mr / 100)
    market_return = (market_cum - 1) * 100
    excess_return = total_return - market_return

    # 夏普比率（年化）
    if len(returns) > 1:
        std = _std(returns)
        risk_free = 3.0 / 252  # 年化3%无风险利率，日化
        sharpe = (avg_return - risk_free) / std * math.sqrt(252) if std > 0 else 0
    else:
        sharpe = 0

    return {
        "total_signals": total_signals,
        "win_rate": round(win_rate, 1),
        "avg_return": round(avg_return, 2),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "profit_loss_ratio": round(profit_loss_ratio, 2),
        "max_drawdown": round(max_dd, 1),
        "total_return": round(total_return, 1),
        "market_return": round(market_return, 1),
        "excess_return": round(excess_return, 1),
        "sharpe_ratio": round(sharpe, 2),
    }


def _std(values: list) -> float:
    n = len(values)
    if n < 2:
        return 0.0
    mean = sum(values) / n
    return math.sqrt(sum((x - mean) ** 2 for x in values) / (n - 1))
