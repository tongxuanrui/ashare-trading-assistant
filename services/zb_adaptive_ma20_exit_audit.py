# -*- coding: utf-8 -*-
"""Full-loop MA20 discovery plus adaptive trailing-exit audit.

Signal: D close. Entry: D+1 open with slippage. Earliest exit: D+2 (T+1).
The ATR profile is frozen from bars known by D. Trailing stops only use the
peak known before the current daily bar, which conservatively avoids assuming
whether a day's high or low occurred first. Maximum holding period is five
sessions as requested. This is offline research and changes no formal code.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
import math
from pathlib import Path
import statistics
from typing import Mapping, Sequence

from services.zb_adaptive_ma20_audit import (
    ROOT,
    apply_variant,
    build_rows,
    chronological_split,
)


OUTPUT = ROOT / "data" / "strategy_replay" / "zb_adaptive_ma20_exit_audit.json"
REPORT = OUTPUT.with_suffix(".md")
BUY_COMMISSION = 0.00025
SELL_COMMISSION = 0.00025
STAMP_DUTY = 0.0005
SLIPPAGE = 0.0005
NOTIONAL = 22_500.0
MAX_HOLD = 5


def commission(amount: float, rate: float) -> float:
    return max(5.0, float(amount) * float(rate))


def volatility_profile(calendar: Sequence[str], signal_index: int, code: str,
                       prices: Mapping) -> dict:
    ranges = []
    for cursor in range(max(1, signal_index - 19), signal_index + 1):
        current = prices.get(code, {}).get(calendar[cursor])
        previous = prices.get(code, {}).get(calendar[cursor - 1])
        if not current or not previous or float(previous.get("close") or 0) <= 0:
            continue
        previous_close = float(previous["close"])
        true_range = max(
            float(current["high"]) - float(current["low"]),
            abs(float(current["high"]) - previous_close),
            abs(float(current["low"]) - previous_close),
        )
        ranges.append(true_range / previous_close * 100)
    atr = statistics.median(ranges) if ranges else 4.0
    if atr <= 2.5:
        profile = {"band": "low", "arm": .03, "trail": .02, "hard_stop": .055}
    elif atr <= 4.5:
        profile = {"band": "medium", "arm": .045, "trail": .03, "hard_stop": .07}
    elif atr <= 7.0:
        profile = {"band": "high", "arm": .06, "trail": .045, "hard_stop": .09}
    else:
        profile = {"band": "extreme", "arm": .08, "trail": .06, "hard_stop": .10}
    return {**profile, "atr_pct": atr, "sample_count": len(ranges), "max_hold": MAX_HOLD}


def execute_trade(row: Mapping, calendar: Sequence[str], prices: Mapping,
                  exit_mode: str = "trailing") -> dict | None:
    positions = {day: index for index, day in enumerate(calendar)}
    signal_index = positions.get(row["signal_date"])
    if signal_index is None or signal_index + 1 >= len(calendar):
        return None
    code = row["code"]
    entry_index = signal_index + 1
    # Both exit modes must be evaluated on the identical mature cohort.  A
    # target hit early must not enter the sample when the corresponding
    # trailing trade has not yet had its full five-session observation window.
    if entry_index + MAX_HOLD >= len(calendar):
        return None
    entry_day = calendar[entry_index]
    entry_bar = prices.get(code, {}).get(entry_day)
    if not entry_bar or float(entry_bar.get("open") or 0) <= 0:
        return None
    entry_price = float(entry_bar["open"]) * (1 + SLIPPAGE)
    qty = math.floor((NOTIONAL - 5) / entry_price / 100) * 100
    if qty <= 0:
        return None
    buy_gross = qty * entry_price
    entry_outlay = buy_gross + commission(buy_gross, BUY_COMMISSION)
    profile = volatility_profile(calendar, signal_index, code, prices)
    peak = float(entry_bar["high"])
    max_adverse = min(0.0, float(entry_bar["low"]) / entry_price - 1)
    exit_day = exit_price = reason = None

    for held in range(1, MAX_HOLD + 1):
        cursor = entry_index + held
        if cursor >= len(calendar):
            break
        day = calendar[cursor]
        bar = prices.get(code, {}).get(day)
        if not bar:
            continue
        max_adverse = min(max_adverse, float(bar["low"]) / entry_price - 1)
        hard = entry_price * (1 - profile["hard_stop"])
        armed_before_bar = peak >= entry_price * (1 + profile["arm"])
        trail = peak * (1 - profile["trail"]) if armed_before_bar else None
        stop = max(hard, trail or 0.0)

        # Conservative daily-bar order: known stop is tested before a fresh
        # intraday profit target. Trailing never uses today's unknown high.
        if float(bar["open"]) <= stop:
            exit_price = float(bar["open"]) * (1 - SLIPPAGE)
            reason = "gap_stop"
        elif float(bar["low"]) <= stop:
            exit_price = stop * (1 - SLIPPAGE)
            reason = "trailing_stop" if trail and trail >= hard else "hard_stop"
        elif exit_mode == "immediate_target":
            target = entry_price * (1 + profile["arm"])
            if float(bar["open"]) >= target:
                exit_price = float(bar["open"]) * (1 - SLIPPAGE)
                reason = "target_open"
            elif float(bar["high"]) >= target:
                exit_price = target * (1 - SLIPPAGE)
                reason = "target_hit"
        if exit_price is None and held >= MAX_HOLD:
            exit_price = float(bar["close"]) * (1 - SLIPPAGE)
            reason = "max_hold_5"
        if exit_price is not None:
            exit_day = day
            break
        peak = max(peak, float(bar["high"]))

    if exit_price is None:
        return None
    sell_gross = qty * exit_price
    sell_cost = commission(sell_gross, SELL_COMMISSION) + sell_gross * STAMP_DUTY
    net = sell_gross - sell_cost
    pnl = net - entry_outlay
    return {
        "code": code,
        "signal_date": row["signal_date"],
        "entry_date": entry_day,
        "exit_date": exit_day,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "return_pct": pnl / entry_outlay * 100,
        "mae_pct": max_adverse * 100,
        "reason": reason,
        "profile": profile,
        "pma20": row["gates"]["pma20"],
        "band": row.get("band"),
    }


def trade_metric(trades: Sequence[Mapping]) -> dict:
    values = [float(trade["return_pct"]) for trade in trades]
    return {
        "trades": len(trades),
        "win_rate": sum(value > 0 for value in values) / len(values) if values else None,
        "mean_return_pct": statistics.fmean(values) if values else None,
        "median_return_pct": statistics.median(values) if values else None,
        "total_independent_pnl_pct": sum(values),
        "mean_mae_pct": statistics.fmean(float(t["mae_pct"]) for t in trades) if trades else None,
        "profit_factor": (
            sum(value for value in values if value > 0)
            / abs(sum(value for value in values if value < 0))
            if any(value < 0 for value in values) else None
        ),
        "exit_reasons": dict(Counter(str(trade["reason"]) for trade in trades)),
        "volatility_bands": dict(Counter(str(trade["profile"]["band"]) for trade in trades)),
    }


def configs() -> list[dict]:
    output = [{"key": "fixed_5", "model": "fixed"}]
    for lower_q in (0.05, 0.10, 0.20, 0.30):
        for upper_q in (0.60, 0.70, 0.80, 0.90):
            output.append({
                "key": f"stock_q{int(lower_q*100):02d}_q{int(upper_q*100):02d}",
                "model": "quantile", "lower_q": lower_q, "upper_q": upper_q,
            })
    for multiplier in (1.00, 1.25, 1.50, 1.75, 2.00):
        output.append({
            "key": f"stock_mean_abs_x{multiplier:.2f}",
            "model": "symmetric_mean_abs", "multiplier": multiplier,
        })
    return output


def variant_rows(rows: Sequence[dict], config: Mapping) -> list[dict]:
    if config["model"] == "fixed":
        return apply_variant(rows, config["key"])
    if config["model"] == "fixed_band":
        return apply_variant(
            rows, config["key"], model="fixed_band",
            fixed_limit=float(config["fixed_limit"]),
        )
    return apply_variant(
        rows, config["key"], config.get("lower_q"), config.get("upper_q"),
        model=config["model"], multiplier=config.get("multiplier"),
    )


def simulate(rows: Sequence[dict], config: Mapping, calendar: Sequence[str],
             prices: Mapping, exit_mode: str) -> tuple[dict, list[dict]]:
    prepared = variant_rows(rows, config)
    trades = []
    for row in prepared:
        if not row["variants"].get(config["key"]):
            continue
        trade = execute_trade(row, calendar, prices, exit_mode=exit_mode)
        if trade:
            trades.append(trade)
    return trade_metric(trades), trades


def acceptable(candidate: Mapping, baseline: Mapping) -> bool:
    if candidate["trades"] < baseline["trades"]:
        return False
    if candidate["mean_return_pct"] < baseline["mean_return_pct"]:
        return False
    if candidate["win_rate"] < baseline["win_rate"] - .03:
        return False
    if candidate["mean_mae_pct"] < baseline["mean_mae_pct"] - .50:
        return False
    return True


def run(days: int = 60) -> dict:
    rows, coverage, context = build_rows(days, include_context=True)
    development, holdout, boundary = chronological_split(rows)
    calendar, prices = context["calendar"], context["prices"]
    base_config = configs()[0]
    fixed_10_config = {
        "key": "fixed_10", "model": "fixed_band", "fixed_limit": 10.0,
    }
    base_dev, _ = simulate(development, base_config, calendar, prices, "trailing")
    grid = []
    for config in configs()[1:]:
        metric, _ = simulate(development, config, calendar, prices, "trailing")
        grid.append({**config, "development": metric, "acceptable": acceptable(metric, base_dev)})
    eligible = [item for item in grid if item["acceptable"]]
    ranked = sorted(
        eligible or grid,
        key=lambda item: (
            item["development"]["mean_return_pct"] or -999,
            item["development"]["profit_factor"] or -999,
            item["development"]["trades"],
        ), reverse=True,
    )
    selected = ranked[0]
    comparisons = {}
    trade_details = {}
    for label, config in (
        ("fixed_5", base_config),
        ("fixed_10", fixed_10_config),
        ("adaptive", selected),
    ):
        comparisons[label] = {}
        for exit_mode in ("trailing", "immediate_target"):
            dev_metric, _ = simulate(development, config, calendar, prices, exit_mode)
            hold_metric, hold_trades = simulate(holdout, config, calendar, prices, exit_mode)
            full_metric, _ = simulate(rows, config, calendar, prices, exit_mode)
            comparisons[label][exit_mode] = {
                "development": dev_metric,
                "holdout": hold_metric,
                "full": full_metric,
            }
            trade_details[f"{label}_{exit_mode}_holdout"] = hold_trades
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "method": {
            "entry": "D+1 open plus 5bp slippage",
            "earliest_exit": "D+2 due to T+1",
            "max_hold_sessions": MAX_HOLD,
            "profile": "formal four ATR bands frozen using data known on signal day",
            "trailing_order": "prior known peak only; stop checked before fresh target",
            "costs": {
                "commission_each_side": BUY_COMMISSION,
                "stamp_duty_sell": STAMP_DUTY,
                "slippage_each_side": SLIPPAGE,
                "minimum_commission": 5,
            },
            "future_data_in_signal_or_profile": False,
        },
        "coverage": {**coverage, "holdout_boundary": boundary},
        "selected_adaptive_config": selected,
        "development_grid": grid,
        "comparisons": comparisons,
        "trade_details": trade_details,
    }


def fmt(value, ratio=False) -> str:
    if value is None:
        return "—"
    return f"{float(value) * (100 if ratio else 1):.2f}%"


def write_report(payload: Mapping) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 珍宝岛逐股MA20＋移动止损完整回测",
        "",
        "信号D日收盘形成，D+1开盘买入；遵守T+1；最长持有5个交易日；计入双边费用、印花税和滑点。",
        f"开发集选出的逐股MA20方案：`{payload['selected_adaptive_config']['key']}`。",
        "",
        "## 隔离验证集",
        "",
        "| MA20 | 退出方式 | 交易数 | 胜率 | 单笔均值 | 中位数 | Profit Factor | 平均MAE |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label in ("fixed_5", "fixed_10", "adaptive"):
        for mode in ("trailing", "immediate_target"):
            item = payload["comparisons"][label][mode]["holdout"]
            lines.append(
                f"| {label} | {mode} | {item['trades']} | {fmt(item['win_rate'], True)} | "
                f"{fmt(item['mean_return_pct'])} | {fmt(item['median_return_pct'])} | "
                f"{item['profit_factor'] if item['profit_factor'] is not None else '—'} | "
                f"{fmt(item['mean_mae_pct'])} |"
            )
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Adaptive MA20 plus trailing exit audit")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    payload = run(args.days)
    if not args.dry_run:
        write_report(payload)
    print(json.dumps({
        "coverage": payload["coverage"],
        "selected": payload["selected_adaptive_config"],
        "comparisons": payload["comparisons"],
        "output": None if args.dry_run else str(OUTPUT),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
