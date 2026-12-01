# -*- coding: utf-8 -*-
"""No-lookahead intraday T overlay for the proven ZB+AB adaptive baseline.

The core position is never changed: 20% of yesterday-available shares may be
sold once and must be bought back the same day.  Decisions use completed
five-minute CH bars and execute on the next bar, with fees and slippage.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.ch_query_gateway import (
    QueryPolicy,
    create_readonly_client,
    fetch_five_minute_bars,
)

BASELINE_PATH = ROOT / "data" / "strategy_replay" / "zb_6m_account_backtest.json"
CACHE_PATH = ROOT / "data" / "strategy_replay" / "zb_t_five_minute_cache.json"
OUTPUT_PATH = ROOT / "data" / "strategy_replay" / "zb_t_overlay_backtest.json"
REPORT_PATH = OUTPUT_PATH.with_suffix(".md")

BUY_COMMISSION = 0.00025
SELL_COMMISSION = 0.00025
STAMP_DUTY = 0.0005
SLIPPAGE = 0.0005
T_SLEEVE = 0.20


def commission(amount: float, rate: float) -> float:
    return max(5.0, amount * rate)


def load_cache() -> dict[str, list[dict]]:
    if not CACHE_PATH.exists():
        return {}
    return json.loads(CACHE_PATH.read_text(encoding="utf-8"))


def serializable_bars(bars: list[dict]) -> list[dict]:
    return [{**bar, "time": bar["time"].isoformat()} for bar in bars]


def parsed_bars(bars: list[dict]) -> list[dict]:
    return [{**bar, "time": datetime.fromisoformat(bar["time"])} for bar in bars]


def continuous(left: dict, right: dict) -> bool:
    return 0 < (right["time"] - left["time"]).total_seconds() <= 10 * 60


def regular_bars(bars: list[dict]) -> list[dict]:
    output = []
    for bar in bars:
        hhmm = bar["time"].hour * 100 + bar["time"].minute
        if 930 <= hhmm <= 1130 or 1300 <= hhmm <= 1455:
            output.append(bar)
    return output


def replay_one_day(code: str, day: str, qty: int, profile: dict, bars: list[dict]):
    t_qty = math.floor(qty * T_SLEEVE / 100) * 100
    if t_qty < 100 or profile.get("band") == "extreme":
        return None
    bars = regular_bars(bars)
    if len(bars) < 40:
        return {"status": "incomplete", "code": code, "date": day, "bars": len(bars)}
    first_hhmm = bars[0]["time"].hour * 100 + bars[0]["time"].minute
    last_hhmm = bars[-1]["time"].hour * 100 + bars[-1]["time"].minute
    if first_hhmm > 935 or last_hhmm < 1455:
        return {"status": "incomplete", "code": code, "date": day, "bars": len(bars)}

    atr = float(profile.get("atr_pct") or 4.0)
    sell_rise_pct = max(0.8, min(2.0, atr * 0.25))
    reversal_pct = max(0.2, min(0.6, atr * 0.05))
    rebuy_drop_pct = max(0.6, min(1.5, atr * 0.18))
    session_open = bars[0]["open"]
    rolling_high = session_open
    cum_buy = cum_sell = cum_big_buy = cum_big_sell = 0.0
    sold = None

    for index, bar in enumerate(bars):
        rolling_high = max(rolling_high, bar["high"])
        cum_buy += bar["buy_amount"]
        cum_sell += bar["sell_amount"]
        cum_big_buy += bar["big_buy_amount"]
        cum_big_sell += bar["big_sell_amount"]
        if index < 1 or index + 1 >= len(bars) or not continuous(bar, bars[index + 1]):
            continue
        two_bar_net = (
            bars[index - 1]["buy_amount"] - bars[index - 1]["sell_amount"]
            + bar["buy_amount"] - bar["sell_amount"]
        )

        if sold is None:
            hhmm = bar["time"].hour * 100 + bar["time"].minute
            rise_pct = (bar["close"] / session_open - 1) * 100
            retreat_pct = (1 - bar["close"] / rolling_high) * 100
            total = cum_buy + cum_sell
            cumulative_buy_ratio = cum_buy / total if total > 0 else 0.5
            strong_breakout = (
                cumulative_buy_ratio >= 0.55
                and cum_big_buy > cum_big_sell
                and bar["close"] >= rolling_high * 0.995
            )
            if (
                hhmm <= 1430 and rise_pct >= sell_rise_pct
                and retreat_pct >= reversal_pct and two_bar_net < 0
                and not strong_breakout
            ):
                execution = bars[index + 1]
                price = execution["open"] * (1 - SLIPPAGE)
                gross = t_qty * price
                sold = {
                    "signal_at": bar["time"].isoformat(),
                    "executed_at": execution["time"].isoformat(),
                    "price": price,
                    "net_proceeds": gross - commission(gross, SELL_COMMISSION)
                    - gross * STAMP_DUTY,
                    "signal_index": index,
                }
            continue

        if index <= sold["signal_index"] + 1:
            continue
        drop_pct = (1 - bar["close"] / sold["price"]) * 100
        if drop_pct >= rebuy_drop_pct and two_bar_net > 0:
            execution = bars[index + 1]
            price = execution["open"] * (1 + SLIPPAGE)
            gross = t_qty * price
            buy_outlay = gross + commission(gross, BUY_COMMISSION)
            return {
                "status": "completed", "code": code, "date": day,
                "qty": t_qty, "band": profile.get("band"),
                "sell_price": sold["price"], "buy_price": price,
                "sell_at": sold["executed_at"],
                "buy_at": execution["time"].isoformat(),
                "forced_buyback": False,
                "net_pnl": sold["net_proceeds"] - buy_outlay,
                "gross_spread_pct": (sold["price"] / price - 1) * 100,
            }

    if sold is None:
        return None
    # Preserve the core position even when the expected pullback never arrives.
    execution = bars[-1]
    price = execution["close"] * (1 + SLIPPAGE)
    gross = t_qty * price
    buy_outlay = gross + commission(gross, BUY_COMMISSION)
    return {
        "status": "completed", "code": code, "date": day,
        "qty": t_qty, "band": profile.get("band"),
        "sell_price": sold["price"], "buy_price": price,
        "sell_at": sold["executed_at"], "buy_at": execution["time"].isoformat(),
        "forced_buyback": True,
        "net_pnl": sold["net_proceeds"] - buy_outlay,
        "gross_spread_pct": (sold["price"] / price - 1) * 100,
    }


def replay_reverse_one_day(
    code: str, day: str, qty: int, profile: dict, bars: list[dict]
):
    """Buy a pullback first, then sell the same quantity of old available stock."""
    t_qty = math.floor(qty * T_SLEEVE / 100) * 100
    if t_qty < 100 or profile.get("band") == "extreme":
        return None
    bars = regular_bars(bars)
    if len(bars) < 40:
        return {"status": "incomplete", "code": code, "date": day, "bars": len(bars)}
    first_hhmm = bars[0]["time"].hour * 100 + bars[0]["time"].minute
    last_hhmm = bars[-1]["time"].hour * 100 + bars[-1]["time"].minute
    if first_hhmm > 935 or last_hhmm < 1455:
        return {"status": "incomplete", "code": code, "date": day, "bars": len(bars)}

    atr = float(profile.get("atr_pct") or 4.0)
    buy_drop_pct = max(0.8, min(2.0, atr * 0.25))
    reversal_pct = max(0.2, min(0.6, atr * 0.05))
    sell_rebound_pct = max(0.6, min(1.5, atr * 0.18))
    session_open = bars[0]["open"]
    rolling_low = session_open
    cum_buy = cum_sell = cum_big_buy = cum_big_sell = 0.0
    bought = None

    for index, bar in enumerate(bars):
        rolling_low = min(rolling_low, bar["low"])
        cum_buy += bar["buy_amount"]
        cum_sell += bar["sell_amount"]
        cum_big_buy += bar["big_buy_amount"]
        cum_big_sell += bar["big_sell_amount"]
        if index < 1 or index + 1 >= len(bars) or not continuous(bar, bars[index + 1]):
            continue
        two_bar_net = (
            bars[index - 1]["buy_amount"] - bars[index - 1]["sell_amount"]
            + bar["buy_amount"] - bar["sell_amount"]
        )
        if bought is None:
            hhmm = bar["time"].hour * 100 + bar["time"].minute
            drop_pct = (1 - bar["close"] / session_open) * 100
            bounce_pct = (bar["close"] / rolling_low - 1) * 100
            total = cum_buy + cum_sell
            cumulative_buy_ratio = cum_buy / total if total > 0 else 0.5
            strong_breakdown = (
                cumulative_buy_ratio <= 0.45
                and cum_big_buy < cum_big_sell
                and bar["close"] <= rolling_low * 1.005
            )
            if (
                hhmm <= 1430 and drop_pct >= buy_drop_pct
                and bounce_pct >= reversal_pct and two_bar_net > 0
                and not strong_breakdown
            ):
                execution = bars[index + 1]
                price = execution["open"] * (1 + SLIPPAGE)
                gross = t_qty * price
                bought = {
                    "signal_at": bar["time"].isoformat(),
                    "executed_at": execution["time"].isoformat(),
                    "price": price,
                    "outlay": gross + commission(gross, BUY_COMMISSION),
                    "signal_index": index,
                }
            continue
        if index <= bought["signal_index"] + 1:
            continue
        rebound_pct = (bar["close"] / bought["price"] - 1) * 100
        if rebound_pct >= sell_rebound_pct and two_bar_net < 0:
            execution = bars[index + 1]
            price = execution["open"] * (1 - SLIPPAGE)
            gross = t_qty * price
            net_proceeds = gross - commission(gross, SELL_COMMISSION) - gross * STAMP_DUTY
            return {
                "status": "completed", "direction": "reverse",
                "code": code, "date": day, "qty": t_qty,
                "band": profile.get("band"), "buy_price": bought["price"],
                "sell_price": price, "buy_at": bought["executed_at"],
                "sell_at": execution["time"].isoformat(), "forced_sell": False,
                "net_pnl": net_proceeds - bought["outlay"],
                "gross_spread_pct": (price / bought["price"] - 1) * 100,
            }
    if bought is None:
        return None
    execution = bars[-1]
    price = execution["close"] * (1 - SLIPPAGE)
    gross = t_qty * price
    net_proceeds = gross - commission(gross, SELL_COMMISSION) - gross * STAMP_DUTY
    return {
        "status": "completed", "direction": "reverse",
        "code": code, "date": day, "qty": t_qty, "band": profile.get("band"),
        "buy_price": bought["price"], "sell_price": price,
        "buy_at": bought["executed_at"], "sell_at": execution["time"].isoformat(),
        "forced_sell": True, "net_pnl": net_proceeds - bought["outlay"],
        "gross_spread_pct": (price / bought["price"] - 1) * 100,
    }


def combine_curve(baseline: dict, pnl_by_day: dict[str, float]) -> tuple[dict, list[dict]]:
    cumulative = 0.0
    curve = []
    for row in baseline["equity_curve"]:
        cumulative += pnl_by_day.get(row["date"], 0.0)
        curve.append({"date": row["date"], "equity": row["equity"] + cumulative})
    month_end = {}
    for row in curve:
        month_end[row["date"][:6]] = row["equity"]
    monthly, previous = {}, 150_000.0
    for month, equity in sorted(month_end.items()):
        monthly[month] = round((equity / previous - 1) * 100, 3)
        previous = equity
    peak = max_drawdown = 0.0
    for row in curve:
        peak = max(peak, row["equity"])
        max_drawdown = min(max_drawdown, row["equity"] / peak - 1)
    return {
        "total_return_pct": round((curve[-1]["equity"] / 150_000 - 1) * 100, 3),
        "max_drawdown_pct": round(max_drawdown * 100, 3),
        "ending_equity": round(curve[-1]["equity"], 2),
        "monthly_return_pct": monthly,
    }, curve


def main() -> None:
    baseline_doc = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    baseline = baseline_doc["ZB_plus_AB_adaptive_trail_stop"]
    dates = [row["date"] for row in baseline["equity_curve"]]
    date_index = {day: index for index, day in enumerate(dates)}
    end_day = dates[-1]
    episodes = list(baseline["trades"]) + [
        {**row, "exit_date": None} for row in baseline["open_positions"]
    ]

    requests: dict[str, dict[str, dict]] = defaultdict(dict)
    for episode in episodes:
        start = date_index[episode["entry_date"]] + 1
        stop = date_index[episode["exit_date"]] if episode.get("exit_date") else len(dates)
        for day in dates[start:stop]:  # exit day excluded: intraday ordering is unknown
            requests[day][episode["code"]] = episode

    cache = load_cache()
    missing = {
        day: sorted(code for code in by_code if f"{day}:{code}" not in cache)
        for day, by_code in requests.items()
    }
    missing = {day: codes for day, codes in missing.items() if codes}
    policy = QueryPolicy(batch_size=20, max_result_rows=10_000)
    client = create_readonly_client(policy)
    try:
        for number, (day, codes) in enumerate(sorted(missing.items()), 1):
            fetched = fetch_five_minute_bars(
                codes, [day], client=client, policy=policy,
            )
            iso_day = datetime.strptime(day, "%Y%m%d").date().isoformat()
            for code in codes:
                bars = fetched.get(code, {}).get(iso_day, [])
                cache[f"{day}:{code}"] = serializable_bars(bars)
            if number % 10 == 0 or number == len(missing):
                CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
                CACHE_PATH.write_text(
                    json.dumps(cache, ensure_ascii=False), encoding="utf-8"
                )
                print(f"CH progress {number}/{len(missing)} dates", flush=True)
    finally:
        client.disconnect()

    t_trades, reverse_t_trades, incomplete = [], [], []
    eligible_stock_days = 0
    for day, by_code in sorted(requests.items()):
        for code, episode in sorted(by_code.items()):
            eligible_stock_days += 1
            bars = parsed_bars(cache.get(f"{day}:{code}", []))
            result = replay_one_day(
                code, day, int(episode["qty"]), episode["exit_profile"], bars
            )
            if result and result["status"] == "completed":
                t_trades.append(result)
            elif result and result["status"] == "incomplete":
                incomplete.append(result)
            reverse = replay_reverse_one_day(
                code, day, int(episode["qty"]), episode["exit_profile"], bars
            )
            if reverse and reverse["status"] == "completed":
                reverse_t_trades.append(reverse)

    pnl_by_day = defaultdict(float)
    for trade in t_trades:
        pnl_by_day[trade["date"]] += trade["net_pnl"]
    combined, combined_curve = combine_curve(baseline, pnl_by_day)
    reverse_pnl_by_day = defaultdict(float)
    for trade in reverse_t_trades:
        reverse_pnl_by_day[trade["date"]] += trade["net_pnl"]
    reverse_combined, _ = combine_curve(baseline, reverse_pnl_by_day)

    total_t_pnl = sum(row["net_pnl"] for row in t_trades)
    result = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "period": [dates[0], end_day],
        "method": "80% core + 20% forward-T sleeve; completed 5m CH bars; next-bar execution",
        "baseline": {
            key: baseline[key] for key in (
                "total_return_pct", "max_drawdown_pct", "win_rate",
                "ending_equity", "monthly_return_pct",
            )
        },
        "combined": combined,
        "t_overlay": {
            "eligible_stock_days": eligible_stock_days,
            "completed_t_trades": len(t_trades),
            "profitable_t_trades": sum(row["net_pnl"] > 0 for row in t_trades),
            "win_rate": round(sum(row["net_pnl"] > 0 for row in t_trades) / len(t_trades), 4)
            if t_trades else None,
            "net_pnl": round(total_t_pnl, 2),
            "forced_buybacks": sum(row["forced_buyback"] for row in t_trades),
            "incomplete_stock_days": len(incomplete),
            "rules": {
                "sleeve_ratio": T_SLEEVE,
                "max_round_trips_per_stock_day": 1,
                "extreme_volatility": "skip",
                "sell": "rise + two-bar L2 outflow + retreat; strong breakout veto",
                "rebuy": "ATR-adaptive drop + two-bar L2 inflow",
                "unfilled_rebuy": "restore core at last complete bar",
                "costs": {
                    "commission_each_side": BUY_COMMISSION,
                    "stamp_sell": STAMP_DUTY,
                    "slippage_each_side": SLIPPAGE,
                },
            },
        },
        "reverse_combined": reverse_combined,
        "reverse_t_overlay": {
            "completed_t_trades": len(reverse_t_trades),
            "profitable_t_trades": sum(row["net_pnl"] > 0 for row in reverse_t_trades),
            "win_rate": round(
                sum(row["net_pnl"] > 0 for row in reverse_t_trades)
                / len(reverse_t_trades), 4
            ) if reverse_t_trades else None,
            "net_pnl": round(sum(row["net_pnl"] for row in reverse_t_trades), 2),
            "forced_sells": sum(row["forced_sell"] for row in reverse_t_trades),
        },
        "data_quality": {"incomplete": incomplete},
        "t_trades": t_trades,
        "reverse_t_trades": reverse_t_trades,
        "v52_v62_modified": False,
    }
    OUTPUT_PATH.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    REPORT_PATH.write_text(
        "\n".join([
            "# ZB+AB自适应退出 + 持仓做T回测",
            "",
            f"- 区间：{dates[0]}—{end_day}",
            f"- 原策略：{baseline['total_return_pct']:+.3f}% / 最大回撤 {baseline['max_drawdown_pct']:.3f}%",
            f"- 加做T：{result['combined']['total_return_pct']:+.3f}% / 最大回撤 {result['combined']['max_drawdown_pct']:.3f}%",
            f"- 做T净贡献：{total_t_pnl:+.2f}元",
            f"- 做T次数：{len(t_trades)}，胜率：{result['t_overlay']['win_rate']}",
            f"- 强制回补：{result['t_overlay']['forced_buybacks']}次",
            f"- 反向T后收益：{reverse_combined['total_return_pct']:+.3f}% / 最大回撤 {reverse_combined['max_drawdown_pct']:.3f}%",
            f"- 反向T净贡献：{result['reverse_t_overlay']['net_pnl']:+.2f}元",
            f"- 数据不完整：{len(incomplete)}个持仓交易日",
            "",
            "说明：核心仓不变；退出日不做T；所有信号使用已完成5分钟条并在下一条执行。",
        ]) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "output": str(OUTPUT_PATH), "combined": result["combined"],
        "t_overlay": result["t_overlay"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
