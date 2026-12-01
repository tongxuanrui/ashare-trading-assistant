# -*- coding: utf-8 -*-
"""Account-level audit for the research-only sector/stock rotation overlay."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
import random
import statistics
from pathlib import Path

from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy
from services.sector_cycle_forecast import ROOT
from services.zb_six_month_account_backtest import simulate, volatility_profile


SOURCE = ROOT / "data" / "strategy_replay" / "sector_rotation_stock_audit.json"
OUTPUT = ROOT / "data" / "strategy_replay" / "sector_rotation_account_audit.json"
REPORT = OUTPUT.with_suffix(".md")
VARIANT = "bullish_rotation_soft_overlay_flow"


def bare(value) -> str:
    return str(value or "").split(".")[0][:6]


def calendar() -> list[str]:
    return [
        row["d"].strftime("%Y%m%d")
        for row in fetchall_dict(
            """SELECT DISTINCT trade_date d FROM stock_l2_daily_features_current
               WHERE source_type='ClickHouse'
                 AND trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-08-07'
               ORDER BY d"""
        )
    ]


def load_prices(dates: list[str], codes: set[str]) -> dict:
    pro = get_proxy()
    prices = defaultdict(dict)
    # ProxyPro caps long per-stock windows.  Fifty-session chunks avoid silent
    # truncation while requiring far fewer calls than one full-market call/day.
    for code in sorted(codes):
        suffix = ".SH" if code.startswith("6") else ".SZ"
        ts_code = code + suffix
        for start in range(0, len(dates), 50):
            window = dates[start:start + 50]
            frame = pro.daily(
                ts_code=ts_code, start_date=window[0], end_date=window[-1],
                fields="ts_code,trade_date,open,high,low,close,pre_close,pct_chg",
            )
            if frame is None:
                continue
            for row in frame.to_dict("records"):
                day = str(row.get("trade_date"))
                if day not in set(window):
                    continue
                prices[code][day] = {
                    key: float(row[key]) for key in ("open", "high", "low", "close", "pre_close")
                }
    return prices


def build_signals(payload: dict, dates: list[str], prices: dict) -> dict:
    index_by_date = {day: index for index, day in enumerate(dates)}
    signals = defaultdict(list)
    rows = payload["variants"][VARIANT]["cycle_results"]
    for cycle in rows:
        day = cycle["trade_date"].replace("-", "")
        index = index_by_date.get(day)
        if index is None:
            continue
        for item in cycle["candidates"]:
            code = bare(item["code"])
            if day not in prices.get(code, {}):
                continue
            signals[day].append({
                "code": code,
                "sector": str(item.get("sector_name") or "unknown"),
                "mode": "ROTATION",
                "score": float(item["combined_expected_return"]),
                "rank": float(item["combined_expected_return"]),
                "exit_profile": volatility_profile(dates, index, code, prices),
            })
        signals[day].sort(key=lambda row: (-row["rank"], row["code"]))
    return signals


def diversify_signals(signals: dict) -> dict:
    result = defaultdict(list)
    for day, rows in signals.items():
        seen = set()
        for row in rows:
            if row["sector"] in seen:
                continue
            seen.add(row["sector"])
            result[day].append(row)
    return result


def no_chase_signals(signals: dict, dates: list[str], prices: dict) -> dict:
    result = defaultdict(list)
    position = {day: index for index, day in enumerate(dates)}
    for day, rows in signals.items():
        index = position.get(day)
        if index is None or index + 1 >= len(dates):
            continue
        next_day = dates[index + 1]
        for row in rows:
            prior = prices.get(row["code"], {}).get(day)
            current = prices.get(row["code"], {}).get(next_day)
            if not prior or not current or prior["close"] <= 0:
                continue
            gap = (current["open"] / prior["close"] - 1) * 100
            atr = float(row["exit_profile"]["atr_pct"])
            chase_limit = max(2.5, min(5.0, atr * .75))
            if gap <= chase_limit:
                result[day].append(row)
    return result


def regime_scaled_signals(signals: dict) -> dict:
    regimes = {
        row["d"].strftime("%Y%m%d"): str(row["regime"])
        for row in fetchall_dict(
            "SELECT trade_date d,regime FROM market_regime_daily ORDER BY trade_date"
        )
    }
    caps = {
        "broad_uptrend": 5,
        "range": 3,
        "rebound_attempt": 3,
        "bottoming_attempt": 2,
        "deterioration_from_strength": 1,
        "broad_downtrend": 1,
        "broad_selloff": 0,
        "insufficient_data": 0,
    }
    result = defaultdict(list)
    for day, rows in signals.items():
        limit = caps.get(regimes.get(day, "insufficient_data"), 0)
        result[day] = list(rows[:limit])
    return result


def price_crosscheck(prices: dict, codes: set[str]) -> dict:
    rows = fetchall_dict(
        """SELECT trade_date,code,pct_chg FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s) AND pct_chg IS NOT NULL""",
        (sorted(codes),),
    )
    deltas = []
    for row in rows:
        code = str(row["code"])
        day = row["trade_date"].strftime("%Y%m%d")
        bar = prices.get(code, {}).get(day)
        if not bar or bar["pre_close"] <= 0:
            continue
        daily = (bar["close"] / bar["pre_close"] - 1) * 100
        deltas.append(abs(daily - float(row["pct_chg"])))
    return {
        "samples": len(deltas),
        "mean_absolute_error_pct_point": sum(deltas) / len(deltas) if deltas else None,
        "max_absolute_error_pct_point": max(deltas) if deltas else None,
    }


def robustness(account: dict) -> dict:
    trades = account.get("trades") or []
    if not trades:
        return {"trades": 0}
    returns = [float(row["return_pct"]) / 100 for row in trades]
    pnls = [float(row["pnl"]) for row in trades]
    total = sum(pnls)
    ordered = sorted(pnls, reverse=True)
    rng = random.Random(42)
    bootstrap = [
        statistics.fmean(rng.choices(returns, k=len(returns)))
        for _ in range(20_000)
    ]
    bootstrap.sort()
    leave_one_out = [sum(pnls[:index] + pnls[index + 1:]) for index in range(len(pnls))]
    return {
        "trades": len(trades),
        "mean_trade_return": statistics.fmean(returns),
        "median_trade_return": statistics.median(returns),
        "largest_winner_pnl_share": max(pnls) / total if total > 0 else None,
        "top2_winner_pnl_share": sum(ordered[:2]) / total if total > 0 else None,
        "bootstrap_mean_95_low": bootstrap[500],
        "bootstrap_mean_95_high": bootstrap[19_500],
        "bootstrap_probability_mean_positive": sum(value > 0 for value in bootstrap) / len(bootstrap),
        "leave_one_out_min_total_pnl": min(leave_one_out),
        "leave_one_out_all_positive": all(value > 0 for value in leave_one_out),
    }


def run() -> dict:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    cycles = source["variants"][VARIANT]["cycle_results"]
    codes = {
        bare(item["code"])
        for cycle in cycles for item in cycle["candidates"]
    }
    dates = calendar()
    prices = load_prices(dates, codes)
    signals = build_signals(source, dates, prices)
    diversified = diversify_signals(signals)
    diversified_no_chase = no_chase_signals(diversified, dates, prices)
    regime_scaled = regime_scaled_signals(diversified_no_chase)
    result = simulate(
        dates, signals, prices, {"ROTATION"}, exit_scheme="adaptive_trail_stop"
    )
    conservative = simulate(
        dates, signals, prices, {"ROTATION"}, exit_scheme="adaptive_trail_stop",
        excluded_bands={"extreme"},
    )
    experiments = {}
    for label, candidate_signals in (
        ("diversified", diversified),
        ("diversified_no_chase", diversified_no_chase),
        ("regime_scaled", regime_scaled),
    ):
        for exit_scheme in (
            "baseline", "adaptive_trail", "adaptive_trail_stop",
            "adaptive_trail_hold", "adaptive",
        ):
            experiments[f"{label}_{exit_scheme}"] = simulate(
                dates, candidate_signals, prices, {"ROTATION"},
                exit_scheme=exit_scheme, excluded_bands={"extreme"},
            )
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "variant": VARIANT,
        "period": [dates[0], dates[-1]],
        "candidate_codes": len(codes),
        "signal_days": len(signals),
        "price_crosscheck": price_crosscheck(prices, codes),
        "assumptions": {
            "entry": "signal close, next-session open plus 5bp slippage",
            "positions": "max 5, each 15% equity, board lots",
            "exit": "T+1, volatility-adaptive hard stop/trailing stop, max 10 sessions",
            "costs": "commission both sides, sell stamp duty, slippage both sides",
        },
        "account": result,
        "account_exclude_extreme_volatility": conservative,
        "experiments": experiments,
        "preferred_research_robustness": robustness(
            experiments["diversified_adaptive_trail_hold"]
        ),
        "production_connected": False,
        "core_modified": False,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT.write_text(render(payload), encoding="utf-8")
    return payload


def render(payload: dict) -> str:
    account = payload["account"]
    conservative = payload["account_exclude_extreme_volatility"]
    experiments = payload["experiments"]
    return "\n".join([
        "# 板块轮动＋个股策略账户回测", "",
        f"- 方案：{payload['variant']}",
        f"- 区间：{payload['period'][0]}—{payload['period'][1]}",
        f"- 信号日：{payload['signal_days']}",
        f"- 累计收益：{account['total_return_pct']:+.3f}%",
        f"- 最大回撤：{account['max_drawdown_pct']:.3f}%",
        f"- 建仓：{account['entries']}；已平仓：{account['closed_trades']}",
        f"- 胜率：{account['win_rate']}", "",
        "## 排除极端波动股", "",
        f"- 累计收益：{conservative['total_return_pct']:+.3f}%",
        f"- 最大回撤：{conservative['max_drawdown_pct']:.3f}%",
        f"- 建仓：{conservative['entries']}；胜率：{conservative['win_rate']}", "",
        "## 策略实验", "",
        "| 方案 | 收益 | 回撤 | 建仓 | 胜率 | 洗出率 |",
        "|---|---:|---:|---:|---:|---:|",
    ] + [
        f"| {name} | {value['total_return_pct']:+.3f}% | "
        f"{value['max_drawdown_pct']:.3f}% | {value['entries']} | "
        f"{value['win_rate']} | {value['washed_out_5d_rate']} |"
        for name, value in experiments.items()
    ] + ["",
        "研究结果未接入生产。",
    ]) + "\n"


if __name__ == "__main__":
    value = run()
    print(json.dumps({
        "variant": value["variant"], "period": value["period"],
        "price_crosscheck": value["price_crosscheck"],
        "account": {key: value["account"][key] for key in (
            "total_return_pct", "max_drawdown_pct", "entries", "closed_trades",
            "win_rate", "average_hold_sessions", "ending_equity",
        )},
        "account_exclude_extreme_volatility": {
            key: value["account_exclude_extreme_volatility"][key] for key in (
                "total_return_pct", "max_drawdown_pct", "entries", "closed_trades",
                "win_rate", "average_hold_sessions", "ending_equity",
            )
        },
        "experiments": {
            name: {key: item[key] for key in (
                "total_return_pct", "max_drawdown_pct", "entries", "closed_trades",
                "win_rate", "average_hold_sessions", "washed_out_5d_rate", "ending_equity",
            )}
            for name, item in value["experiments"].items()
        },
    }, ensure_ascii=False, indent=2))
