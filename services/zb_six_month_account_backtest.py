# -*- coding: utf-8 -*-
"""Six-month simulation of the historical ZB/AB gates on a fixed universe."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy

ARCHIVE = ROOT / "data" / "v52_daily" / "archive"
OUTPUT = ROOT / "data" / "strategy_replay" / "zb_6m_account_backtest.json"
REPORT = OUTPUT.with_suffix(".md")
INITIAL_CASH = 150_000.0
SLOT_RATIO = 0.15
MAX_POSITIONS = 5
BUY_COMMISSION = 0.00025
SELL_COMMISSION = 0.00025
STAMP_DUTY = 0.0005
SLIPPAGE = 0.0005


def bare(value):
    return str(value or "").split(".")[0][:6]


def load_scores(dates, codes):
    scores, provenance, bad = {}, {}, []
    for day in dates:
        choices = [
            ARCHIVE / f"v52_locked_{day}_close.json",
            ARCHIVE / f"v52_{day}_close.json",
        ]
        selected = None
        for path in choices:
            if not path.exists():
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            if (payload.get("quality") or {}).get("quality_passed"):
                selected = (path, payload)
                break
        if selected is None:
            bad.append(day)
            continue
        path, payload = selected
        provenance[day] = "locked" if "v52_locked_" in path.name else "standard"
        for row in payload.get("results") or []:
            code = bare(row.get("code"))
            if code in codes:
                scores[(code, day)] = row
    return scores, provenance, bad


def load_market_data(dates, codes):
    pro = get_proxy()
    prices, moneyflow = defaultdict(dict), defaultdict(dict)
    wanted = set(codes)
    # ProxyPro intentionally caps per-stock daily windows at 60 rows. Querying
    # one market date at a time avoids silently dropping February-April.
    for day in dates:
        frame = pro.daily(
            trade_date=day,
            fields="ts_code,trade_date,open,high,low,close,pre_close",
        )
        if frame is not None:
            for row in frame.to_dict("records"):
                code = bare(row.get("ts_code"))
                if code in wanted:
                    prices[code][day] = {
                        key: float(row[key])
                        for key in ("open", "high", "low", "close", "pre_close")
                    }
        frame = pro.moneyflow(
            trade_date=day,
            fields="ts_code,trade_date,net_mf_amount",
        )
        if frame is None:
            continue
        for row in frame.to_dict("records"):
            code = bare(row.get("ts_code"))
            if code in wanted:
                moneyflow[code][day] = float(row.get("net_mf_amount") or 0)
    return prices, moneyflow


def volatility_profile(dates, index, code, prices):
    """Freeze an exit profile using only bars known on the signal date."""
    ranges = []
    for cursor in range(max(1, index - 19), index + 1):
        current = prices.get(code, {}).get(dates[cursor])
        previous = prices.get(code, {}).get(dates[cursor - 1])
        if not current or not previous or previous["close"] <= 0:
            continue
        true_range = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"]),
        )
        ranges.append(true_range / previous["close"] * 100)
    atr = statistics.median(ranges) if ranges else 4.0
    if atr <= 2.5:
        return {"band": "low", "atr_pct": atr, "arm": .03, "trail": .02,
                "hard_stop": .055, "max_hold": 15}
    if atr <= 4.5:
        return {"band": "medium", "atr_pct": atr, "arm": .045, "trail": .03,
                "hard_stop": .07, "max_hold": 15}
    if atr <= 7.0:
        return {"band": "high", "atr_pct": atr, "arm": .06, "trail": .045,
                "hard_stop": .09, "max_hold": 20}
    return {"band": "extreme", "atr_pct": atr, "arm": .08, "trail": .06,
            "hard_stop": .10, "max_hold": 20}


def build_signals(dates, codes, scores, l2, moneyflow, prices):
    signals = defaultdict(list)
    data_failures = 0
    for index in range(2, len(dates) - 1):
        day, prior3 = dates[index], dates[index - 2:index + 1]
        for code in codes:
            score_rows = [scores.get((code, item)) for item in prior3]
            flow_rows = [l2.get((code, item)) for item in prior3]
            if not all(score_rows) or not all(flow_rows) or not all(
                item in moneyflow.get(code, {}) for item in prior3
            ):
                data_failures += 1
                continue
            if not all(row["completeness_status"] == "COMPLETE" for row in flow_rows):
                data_failures += 1
                continue
            values = [float(row.get("score") or 0) for row in score_rows]
            current = score_rows[-1]
            low = (
                abs(float(current.get("pma20"))) <= 5
                and float(current.get("pct_chg")) <= 5
            )
            rising = values[-1] >= values[-2] >= values[-3] and values[-1] > values[-3]
            ch = [float(row.get("super_net_1m") or 0) for row in flow_rows]
            ts = [moneyflow[code][item] for item in prior3]
            ch_ok = sum(ch) > 0 and sum(value > 0 for value in ch) >= 2
            ts_ok = sum(ts) > 0 and sum(value > 0 for value in ts) >= 2
            if not (low and rising and ch_ok and ts_ok and values[-1] >= 40):
                continue
            mode = "ZB" if values[-1] < 60 else "AB"
            signals[day].append({
                "code": code,
                "mode": mode,
                "score": values[-1],
                "score_close": float(current.get("close") or 0),
                "rank": values[-1] + values[-1] - values[-3] + sum(x > 0 for x in ts) * 5,
                "exit_profile": volatility_profile(dates, index, code, prices),
            })
        signals[day].sort(key=lambda row: (-row["rank"], row["code"]))
    return signals, data_failures


def commission(amount, rate):
    return max(5.0, amount * rate)


def simulate(
    dates, signals, prices, allowed_modes, exit_scheme="baseline",
    excluded_bands=None,
):
    excluded_bands = set(excluded_bands or ())
    cash, positions, trades = INITIAL_CASH, {}, []
    equity_curve, month_end = [], {}
    pending = defaultdict(list)
    for index, day in enumerate(dates):
        if index:
            pending[day] = [
                s for s in signals.get(dates[index - 1], [])
                if s["mode"] in allowed_modes
                and s["exit_profile"]["band"] not in excluded_bands
            ]

        # Opening orders cannot use proceeds or slots from later exits.
        # Enter next open, highest ranked first, in board lots.
        mark_equity = cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get("open", pos["entry_price"])
            for code, pos in positions.items()
        )
        for signal in pending.get(day, []):
            code = signal["code"]
            if len(positions) >= MAX_POSITIONS or code in positions:
                continue
            bar = prices.get(code, {}).get(day)
            if not bar:
                continue
            price = bar["open"] * (1 + SLIPPAGE)
            budget = min(mark_equity * SLOT_RATIO, cash)
            qty = math.floor((budget - 5) / price / 100) * 100
            if qty <= 0:
                continue
            gross = qty * price
            fee = commission(gross, BUY_COMMISSION)
            if gross + fee > cash:
                continue
            cash -= gross + fee
            adaptive = signal["exit_profile"]
            if exit_scheme == "baseline":
                selected_profile = {
                    "band": "baseline", "atr_pct": adaptive["atr_pct"],
                    "arm": .03, "trail": .02, "hard_stop": .07, "max_hold": 10,
                }
            elif exit_scheme == "adaptive_trail":
                selected_profile = {
                    **adaptive, "hard_stop": .07, "max_hold": 10,
                }
            elif exit_scheme == "adaptive_trail_hold":
                selected_profile = {**adaptive, "hard_stop": .07}
            elif exit_scheme == "adaptive_trail_stop":
                selected_profile = {**adaptive, "max_hold": 10}
            else:
                selected_profile = adaptive
            positions[code] = {
                "qty": qty, "entry_price": price, "entry_outlay": gross + fee,
                "entry_date": day, "entry_index": index, "peak": bar["high"],
                "mode": signal["mode"],
                "exit_profile": selected_profile,
            }

        # Existing positions may be sold from T+1 onward. Trailing stops use
        # the peak known before today's bar, avoiding unknown intraday ordering.
        for code, pos in list(positions.items()):
            bar = prices.get(code, {}).get(day)
            if not bar or index <= pos["entry_index"]:
                continue
            exit_price = reason = None
            profile = pos["exit_profile"]
            hard = pos["entry_price"] * (1 - profile["hard_stop"])
            prior_trail = (
                pos["peak"] * (1 - profile["trail"])
                if pos["peak"] >= pos["entry_price"] * (1 + profile["arm"])
                else None
            )
            stop = max(hard, prior_trail or 0)
            if bar["open"] <= stop:
                exit_price, reason = bar["open"] * (1 - SLIPPAGE), "gap_stop"
            elif bar["low"] <= stop:
                exit_price, reason = stop * (1 - SLIPPAGE), "stop"
            elif index - pos["entry_index"] >= profile["max_hold"]:
                exit_price, reason = bar["close"] * (1 - SLIPPAGE), "max_hold"
            if exit_price is not None:
                gross = pos["qty"] * exit_price
                fee = commission(gross, SELL_COMMISSION) + gross * STAMP_DUTY
                cash += gross - fee
                pnl = gross - fee - pos["entry_outlay"]
                trades.append({
                    "code": code, "mode": pos["mode"], "entry_date": pos["entry_date"],
                    "entry_price": pos["entry_price"], "entry_outlay": pos["entry_outlay"],
                    "qty": pos["qty"],
                    "exit_date": day, "exit_price": exit_price, "reason": reason,
                    "hold_sessions": index - pos["entry_index"], "pnl": pnl,
                    "return_pct": pnl / pos["entry_outlay"] * 100,
                    "exit_profile": profile,
                })
                del positions[code]
            else:
                pos["peak"] = max(pos["peak"], bar["high"])

        equity = cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get("close", pos["entry_price"])
            for code, pos in positions.items()
        )
        equity_curve.append((day, equity))
        month_end[day[:6]] = equity

    months, previous = {}, INITIAL_CASH
    for month, equity in sorted(month_end.items()):
        months[month] = round((equity / previous - 1) * 100, 3)
        previous = equity
    peak, max_dd = 0.0, 0.0
    for _, equity in equity_curve:
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)
    index_by_date = {day: index for index, day in enumerate(dates)}
    washed = 0
    wash_eligible = 0
    for trade in trades:
        if trade["reason"] not in {"stop", "gap_stop"}:
            continue
        wash_eligible += 1
        start = index_by_date[trade["exit_date"]] + 1
        future = [
            prices.get(trade["code"], {}).get(day)
            for day in dates[start:start + 5]
        ]
        future_high = max((bar["high"] for bar in future if bar), default=0)
        if future_high >= trade["exit_price"] * 1.05:
            washed += 1
    return {
        "exit_scheme": exit_scheme,
        "excluded_bands": sorted(excluded_bands),
        "monthly_return_pct": months,
        "total_return_pct": round((equity_curve[-1][1] / INITIAL_CASH - 1) * 100, 3),
        "max_drawdown_pct": round(max_dd * 100, 3),
        "entries": len(trades) + len(positions),
        "closed_trades": len(trades),
        "win_rate": round(sum(t["pnl"] > 0 for t in trades) / len(trades), 4) if trades else None,
        "average_hold_sessions": round(
            statistics.fmean(t["hold_sessions"] for t in trades), 2
        ) if trades else None,
        "washed_out_5d_rate": round(washed / wash_eligible, 4) if wash_eligible else None,
        "washed_out_5d_count": washed,
        "ending_positions": len(positions),
        "equity_curve": [
            {"date": day, "equity": round(equity, 2)}
            for day, equity in equity_curve
        ],
        "open_positions": [
            {
                "code": code, "mode": pos["mode"],
                "entry_date": pos["entry_date"], "entry_price": pos["entry_price"],
                "entry_outlay": pos["entry_outlay"], "qty": pos["qty"],
                "exit_profile": pos["exit_profile"],
            }
            for code, pos in sorted(positions.items())
        ],
        "ending_equity": round(equity_curve[-1][1], 2),
        "trades": trades,
    }


def _prior_stop(pos, cost_key):
    """Return protective levels known before the current session."""
    profile = pos["exit_profile"]
    cost = pos[cost_key] / pos["qty"]
    hard = cost * (1 - profile["hard_stop"])
    trail = 0.0
    if not pos.get("trail_reduced") and pos["peak"] >= cost * (1 + profile["arm"]):
        trail = pos["peak"] * (1 - profile["trail"])
    return hard, trail


def simulate_philosophy(
    dates, signals, prices, scores, l2, market_regimes,
    stock_sectors, sector_regimes,
):
    """Replay the user's five-position, staged-entry, core-plus-T philosophy."""
    regime_caps = {
        "broad_selloff": .20, "broad_downtrend": .20,
        "bottoming_attempt": .30, "rebound_attempt": .40,
        "deterioration_from_strength": .40, "range": .50,
        "broad_uptrend": .80, "insufficient_data": .20,
    }
    cash, positions = INITIAL_CASH, {}
    equity_curve, month_end, closed_cycles = [], {}, []
    entry_count = add_count = t_sell_count = chase_skips = regime_skips = 0

    def sell(code, qty, price, day, reason):
        nonlocal cash, t_sell_count
        pos = positions[code]
        qty = min(int(qty), int(pos["qty"]))
        if qty <= 0:
            return
        gross = qty * price
        fee = commission(gross, SELL_COMMISSION) + gross * STAMP_DUTY
        allocated = pos["cost_basis"] * qty / pos["qty"]
        pnl = gross - fee - allocated
        cash += gross - fee
        pos["qty"] -= qty
        pos["cost_basis"] -= allocated
        # A newly purchased trading lot is locked until the next session.
        from_t = min(qty, pos["t_qty"], pos.get("sellable_t", pos["t_qty"]))
        pos["t_qty"] -= from_t
        remaining = qty - from_t
        pos["core_qty"] = max(0, pos["core_qty"] - remaining)
        pos["cycle_pnl"] += pnl
        if reason == "t_take_profit":
            t_sell_count += 1
        if pos["qty"] <= 0:
            closed_cycles.append({
                "code": code, "entry_date": pos["entry_date"], "exit_date": day,
                "reason": reason, "pnl": pos["cycle_pnl"],
                "hold_sessions": pos["last_index"] - pos["entry_index"],
                "layers": pos["layers"], "sector": pos["sector"],
            })
            del positions[code]

    def buy(code, amount, price, day, index, signal, sector, is_add=False):
        nonlocal cash, entry_count, add_count
        qty = math.floor((min(amount, cash) - 5) / price / 100) * 100
        if qty <= 0:
            return False
        gross = qty * price
        fee = commission(gross, BUY_COMMISSION)
        if gross + fee > cash:
            return False
        cash -= gross + fee
        if code not in positions:
            positions[code] = {
                "qty": qty, "core_qty": qty, "t_qty": 0,
                "cost_basis": gross + fee, "cycle_pnl": 0.0,
                "entry_date": day, "entry_index": index, "last_index": index,
                "last_add_price": price, "layers": 1, "peak": price,
                "entry_score": signal["score"], "exit_profile": signal["exit_profile"],
                "sector": sector, "pending_exit": False, "pending_t_sell": False,
                "trail_reduced": False,
            }
            entry_count += 1
        else:
            pos = positions[code]
            pos["sellable_t"] = pos["t_qty"]
            pos["qty"] += qty
            pos["core_qty"] += qty // 2
            pos["t_qty"] += qty - qty // 2
            pos["cost_basis"] += gross + fee
            pos["last_add_price"] = price
            pos["layers"] += 1
            pos["pending_t_sell"] = False
            pos["trail_reduced"] = False
            add_count += 1
        return True

    for index, day in enumerate(dates):
        prior_day = dates[index - 1] if index else None

        # Decisions made after the previous close execute at today's open.
        for code in list(positions):
            pos = positions.get(code)
            bar = prices.get(code, {}).get(day)
            if not pos or not bar or index <= pos["entry_index"]:
                continue
            pos["last_index"] = index
            if pos["pending_exit"]:
                sell(code, pos["qty"], bar["open"] * (1 - SLIPPAGE), day, "trend_break")
                continue
            if pos["pending_t_sell"] and pos["t_qty"] > 0:
                sell(code, pos["t_qty"], bar["open"] * (1 - SLIPPAGE), day, "t_take_profit")
                if code in positions:
                    positions[code]["pending_t_sell"] = False

        overnight = {code: pos.copy() for code, pos in positions.items()}
        open_equity = cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get("open", pos["cost_basis"] / pos["qty"])
            for code, pos in positions.items()
        )
        signal_day = prior_day
        if signal_day:
            regime = market_regimes.get(signal_day, "insufficient_data")
            total_cap = regime_caps.get(regime, .35)
            current_exposure = open_equity - cash

            def sector_value(sector):
                return sum(
                    pos["qty"] * prices.get(code, {}).get(day, {}).get("open", pos["cost_basis"] / pos["qty"])
                    for code, pos in positions.items() if pos["sector"] == sector
                )

            # Existing positions get first right to add on a confirmed pullback.
            for code in list(positions):
                pos = positions.get(code)
                bar = prices.get(code, {}).get(day)
                prior_bar = prices.get(code, {}).get(signal_day)
                score_row = scores.get((code, signal_day))
                flow_row = l2.get((code, signal_day))
                sector_state = sector_regimes.get((pos["sector"], signal_day), "mixed")
                if (
                    not pos or not bar or not prior_bar or not score_row or not flow_row
                    or sector_state == "broad_outflow"
                    or float(score_row.get("score") or 0) < max(40, pos["entry_score"] - 5)
                    or sum(
                        float((l2.get((code, value)) or {}).get("super_net_1m") or 0)
                        for value in dates[max(0, index - 2):index]
                    ) <= 0
                    or prior_bar["close"] > pos["last_add_price"] * .995
                    or bar["open"] <= max(_prior_stop(pos, "cost_basis"))
                    or index - pos["entry_index"] >= 20
                    or pos["qty"] * bar["open"] >= open_equity * .24
                    or (pos["layers"] >= 3 and pos["t_qty"] > 0)
                    or current_exposure >= open_equity * total_cap
                    or sector_value(pos["sector"]) >= open_equity * .40
                ):
                    continue
                signal = {
                    "score": float(score_row.get("score") or 0),
                    "exit_profile": pos["exit_profile"],
                }
                budget = min(
                    open_equity * .06,
                    open_equity * .24 - pos["qty"] * bar["open"],
                    open_equity * total_cap - current_exposure,
                    open_equity * .40 - sector_value(pos["sector"]),
                )
                if buy(code, budget, bar["open"] * (1 + SLIPPAGE), day, index, signal, pos["sector"], True):
                    current_exposure += budget

            # New positions: no chase, sector outflow rejection, highest rank first.
            for signal in signals.get(signal_day, []):
                code = signal["code"]
                if code in positions or len(positions) >= MAX_POSITIONS:
                    continue
                bar = prices.get(code, {}).get(day)
                prior_bar = prices.get(code, {}).get(signal_day)
                sector = stock_sectors.get((code, signal_day), "unknown")
                sector_state = sector_regimes.get((sector, signal_day), "mixed")
                if not bar or not prior_bar or sector_state == "broad_outflow":
                    regime_skips += 1
                    continue
                atr = float(signal["exit_profile"]["atr_pct"])
                chase_limit = max(2.0, min(4.0, atr * .6))
                gap = (bar["open"] / prior_bar["close"] - 1) * 100
                if gap > chase_limit:
                    chase_skips += 1
                    continue
                if current_exposure >= open_equity * total_cap:
                    regime_skips += 1
                    continue
                starter_ratio = .12 if signal["mode"] == "AB" else .08
                budget = min(
                    open_equity * starter_ratio,
                    open_equity * total_cap - current_exposure,
                    open_equity * .40 - sector_value(sector),
                )
                if buy(code, budget, bar["open"] * (1 + SLIPPAGE), day, index, signal, sector):
                    current_exposure += budget

        # Only yesterday's inventory is eligible for intraday sales.
        for code, pos in overnight.items():
            bar = prices.get(code, {}).get(day)
            if not bar:
                continue
            hard, trail = _prior_stop(pos, "cost_basis")
            if bar["open"] <= hard:
                sell(code, pos["qty"], bar["open"] * (1 - SLIPPAGE), day, "gap_stop")
                continue
            remaining = pos["qty"]
            # A later low cannot undo a reduction already triggered at the open.
            at_open = trail and bar["open"] <= trail
            if trail and (at_open or hard < bar["low"] <= trail):
                reduction = pos["t_qty"] or math.floor(remaining * .30 / 100) * 100
                trigger = bar["open"] if at_open else trail
                sell(code, reduction, trigger * (1 - SLIPPAGE), day, "adaptive_profit")
                remaining -= reduction
                if code in positions:
                    positions[code]["trail_reduced"] = True
                if not remaining or bar["low"] > hard:
                    continue
            if bar["low"] <= hard:
                sell(code, remaining, hard * (1 - SLIPPAGE), day, "adaptive_stop")
            elif index - pos["entry_index"] >= 20:
                sell(code, pos["qty"], bar["close"] * (1 - SLIPPAGE), day, "max_20_sessions")
            else:
                positions[code]["peak"] = max(pos["peak"], bar["high"])

        # End-of-day evidence schedules tomorrow's trend/T action.
        for code, pos in list(positions.items()):
            bar = prices.get(code, {}).get(day)
            if not bar:
                continue
            pos.pop("sellable_t", None)
            pos["last_index"] = index
            recent_days = dates[max(0, index - 2):index + 1]
            recent_scores = [scores.get((code, value)) for value in recent_days]
            recent_flows = [l2.get((code, value)) for value in recent_days]
            if len(recent_scores) == 3 and all(recent_scores) and all(recent_flows):
                score_values = [float(row.get("score") or 0) for row in recent_scores]
                flow_values = [float(row.get("super_net_1m") or 0) for row in recent_flows]
                pos["pending_exit"] = bool(
                    (
                        score_values[-1] < 40 and score_values[-2] < 40
                        and sum(flow_values[-2:]) < 0
                    )
                    or (
                        score_values[-1] < score_values[-2] < score_values[-3]
                        and score_values[-1] <= pos["entry_score"] - 10
                        and sum(flow_values) < 0
                    )
                )
            if pos["t_qty"] > 0:
                t_cost = pos["cost_basis"] / pos["qty"]
                rebound = max(.015, min(.04, pos["exit_profile"]["atr_pct"] * .005))
                sector_state = sector_regimes.get((pos["sector"], day), "mixed")
                pos["pending_t_sell"] = bool(
                    bar["close"] >= t_cost * (1 + rebound)
                    or sector_state == "crowded_leadership"
                )

        equity = cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get("close", pos["cost_basis"] / pos["qty"])
            for code, pos in positions.items()
        )
        equity_curve.append((day, equity))
        month_end[day[:6]] = equity

    months, previous = {}, INITIAL_CASH
    for month, equity in sorted(month_end.items()):
        months[month] = round((equity / previous - 1) * 100, 3)
        previous = equity
    peak, max_drawdown = 0.0, 0.0
    for _, equity in equity_curve:
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1)
    return {
        "monthly_return_pct": months,
        "total_return_pct": round((equity_curve[-1][1] / INITIAL_CASH - 1) * 100, 3),
        "max_drawdown_pct": round(max_drawdown * 100, 3),
        "position_cycles": entry_count,
        "entries": entry_count,
        "closed_cycles": len(closed_cycles),
        "closed_win_rate": round(
            sum(row["pnl"] > 0 for row in closed_cycles) / len(closed_cycles), 4
        ) if closed_cycles else None,
        "win_rate": round(
            sum(row["pnl"] > 0 for row in closed_cycles) / len(closed_cycles), 4
        ) if closed_cycles else None,
        "add_actions": add_count,
        "t_sell_actions": t_sell_count,
        "chase_skips": chase_skips,
        "regime_or_sector_skips": regime_skips,
        "ending_positions": len(positions),
        "ending_equity": round(equity_curve[-1][1], 2),
        "closed_cycle_details": closed_cycles,
    }


def simulate_effective_overlay(
    dates, signals, prices, market_regimes, stock_sectors,
):
    """Keep ZB/AB plus adaptive exits; add only testable portfolio disciplines.

    Market state only controls *new* risk. It never forces an existing trend
    position out. A repeated signal on a non-rising day may complete a starter
    position to 15%; this is the daily-bar-safe approximation of adding on a
    confirmed pullback. Intraday T trading is intentionally excluded because
    daily OHLC cannot establish an unambiguous transaction order.
    """
    regime_caps = {
        "broad_selloff": .30, "broad_downtrend": .30,
        "bottoming_attempt": .45, "rebound_attempt": .60,
        "deterioration_from_strength": .45, "range": .60,
        "broad_uptrend": .75, "insufficient_data": .30,
    }
    regime_size = {
        "broad_selloff": .65, "broad_downtrend": .65,
        "bottoming_attempt": .80, "rebound_attempt": 1.00,
        "deterioration_from_strength": .75, "range": 1.00,
        "broad_uptrend": 1.25, "insufficient_data": .65,
    }
    cash, positions, trades = INITIAL_CASH, {}, []
    equity_curve, month_end = [], {}
    entry_count = add_count = chase_skips = regime_skips = sector_skips = 0
    separated_adds = 0

    def marked(day, field="open"):
        return cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get(
                field, pos["entry_outlay"] / pos["qty"]
            )
            for code, pos in positions.items()
        )

    for index, day in enumerate(dates):
        overnight = {code: pos.copy() for code, pos in positions.items()}
        additions = {}
        if index:
            signal_day = dates[index - 1]
            regime = market_regimes.get(signal_day, "insufficient_data")
            total_cap = regime_caps.get(regime, .45)
            size_factor = regime_size.get(regime, .80)
            open_equity = marked(day, "open")

            def sector_value(sector):
                return sum(
                    pos["qty"] * prices.get(code, {}).get(day, {}).get(
                        "open", pos["entry_outlay"] / pos["qty"]
                    )
                    for code, pos in positions.items()
                    if pos["sector"] == sector
                )

            for signal in signals.get(signal_day, []):
                code = signal["code"]
                bar = prices.get(code, {}).get(day)
                prior_bar = prices.get(code, {}).get(signal_day)
                before_bar = prices.get(code, {}).get(dates[index - 2]) if index >= 2 else None
                if not bar or not prior_bar:
                    continue
                atr = float(signal["exit_profile"]["atr_pct"])
                chase_limit = max(2.5, min(5.0, atr * .75))
                gap = (bar["open"] / prior_bar["close"] - 1) * 100
                if gap > chase_limit:
                    chase_skips += 1
                    continue
                exposure = open_equity - cash
                if exposure >= open_equity * total_cap:
                    regime_skips += 1
                    continue
                sector = stock_sectors.get((code, signal_day), "unknown")
                sector_room = open_equity * .35 - sector_value(sector)
                if sector_room <= 0:
                    sector_skips += 1
                    continue

                if code in positions:
                    pos = positions[code]
                    # A second valid signal plus a flat/down close is the
                    # no-lookahead approximation of a confirmed pullback.
                    if (
                        code not in overnight or pos["layers"] >= 2 or not before_bar
                        or bar["open"] <= max(_prior_stop(pos, "entry_outlay"))
                        or index - pos["entry_index"] >= pos["exit_profile"]["max_hold"]
                        or prior_bar["close"] > before_bar["close"]
                        or signal["score"] < pos["entry_score"]
                    ):
                        continue
                    target = open_equity * .15
                    current = pos["qty"] * bar["open"]
                    budget = min(
                        target - current, sector_room,
                        open_equity * total_cap - exposure, cash,
                    )
                    is_add = True
                else:
                    if len(positions) >= MAX_POSITIONS:
                        continue
                    starter = (.10 if signal["mode"] == "AB" else .08) * size_factor
                    budget = min(
                        open_equity * min(starter, .15), sector_room,
                        open_equity * total_cap - exposure, cash,
                    )
                    is_add = False
                price = bar["open"] * (1 + SLIPPAGE)
                qty = math.floor((budget - 5) / price / 100) * 100
                if qty <= 0:
                    continue
                gross = qty * price
                fee = commission(gross, BUY_COMMISSION)
                if gross + fee > cash:
                    continue
                cash -= gross + fee
                if is_add:
                    pos = positions[code]
                    additions[code] = signal
                    pos["qty"] += qty
                    pos["entry_outlay"] += gross + fee
                    pos["layers"] += 1
                    add_count += 1
                else:
                    profile = {**signal["exit_profile"], "max_hold": 10}
                    positions[code] = {
                        "qty": qty, "entry_price": price,
                        "entry_outlay": gross + fee, "entry_date": day,
                        "entry_index": index, "peak": bar["high"],
                        "mode": signal["mode"], "entry_score": signal["score"],
                        "sector": sector, "layers": 1,
                        "exit_profile": profile,
                    }
                    entry_count += 1

        # Apply exits to overnight lots after all opening orders are fixed.
        for code, pos in overnight.items():
            bar = prices.get(code, {}).get(day)
            if not bar:
                continue
            profile = pos["exit_profile"]
            stop = max(_prior_stop(pos, "entry_outlay"))
            exit_price = reason = None
            if bar["open"] <= stop:
                exit_price, reason = bar["open"] * (1 - SLIPPAGE), "gap_stop"
            elif bar["low"] <= stop:
                exit_price, reason = stop * (1 - SLIPPAGE), "stop"
            elif index - pos["entry_index"] >= profile["max_hold"]:
                exit_price, reason = bar["close"] * (1 - SLIPPAGE), "max_hold"
            if exit_price is not None:
                gross = pos["qty"] * exit_price
                fee = commission(gross, SELL_COMMISSION) + gross * STAMP_DUTY
                cash += gross - fee
                pnl = gross - fee - pos["entry_outlay"]
                trades.append({
                    "code": code, "mode": pos["mode"],
                    "entry_date": pos["entry_date"], "exit_date": day,
                    "exit_price": exit_price, "reason": reason,
                    "hold_sessions": index - pos["entry_index"], "pnl": pnl,
                    "return_pct": pnl / pos["entry_outlay"] * 100,
                    "layers": pos["layers"], "exit_profile": profile,
                })
                current = positions[code]
                if current["qty"] == pos["qty"]:
                    del positions[code]
                else:
                    # A stop closed the carried lot. The opening addition is
                    # still locked and retains its own cost including fees.
                    added = additions[code]
                    separated_adds += 1
                    current.update(
                        qty=current["qty"] - pos["qty"],
                        entry_outlay=current["entry_outlay"] - pos["entry_outlay"],
                        entry_price=bar["open"] * (1 + SLIPPAGE),
                        entry_date=day, entry_index=index, peak=bar["high"],
                        layers=1, entry_score=added["score"], mode=added["mode"],
                        exit_profile={**added["exit_profile"], "max_hold": 10},
                    )
            else:
                positions[code]["peak"] = max(pos["peak"], bar["high"])

        equity = marked(day, "close")
        equity_curve.append((day, equity))
        month_end[day[:6]] = equity

    months, previous = {}, INITIAL_CASH
    for month, equity in sorted(month_end.items()):
        months[month] = round((equity / previous - 1) * 100, 3)
        previous = equity
    peak = max_drawdown = 0.0
    for _, equity in equity_curve:
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1)
    return {
        "exit_scheme": "adaptive_trail_stop_effective_overlay",
        "monthly_return_pct": months,
        "total_return_pct": round((equity_curve[-1][1] / INITIAL_CASH - 1) * 100, 3),
        "max_drawdown_pct": round(max_drawdown * 100, 3),
        "entries": entry_count, "closed_trades": len(trades),
        "separated_adds": separated_adds,
        "win_rate": round(sum(t["pnl"] > 0 for t in trades) / len(trades), 4) if trades else None,
        "average_hold_sessions": round(statistics.fmean(t["hold_sessions"] for t in trades), 2) if trades else None,
        "add_actions": add_count, "chase_skips": chase_skips,
        "regime_skips": regime_skips, "sector_skips": sector_skips,
        "ending_positions": len(positions),
        "ending_equity": round(equity_curve[-1][1], 2), "trades": trades,
    }


def main():
    dates = [row["d"].strftime("%Y%m%d") for row in fetchall_dict(
        """SELECT DISTINCT trade_date d FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND trade_date BETWEEN DATE '2026-02-02'
           AND DATE '2026-07-31' ORDER BY d"""
    )]
    codes = [row["code"] for row in fetchall_dict(
        "SELECT code FROM pool_locked_codes WHERE enabled ORDER BY priority,code"
    )]
    scores, provenance, bad_dates = load_scores(dates, set(codes))
    if bad_dates:
        raise RuntimeError(f"invalid v5.2 dates: {bad_dates}")
    l2_rows = fetchall_dict(
        """SELECT code,to_char(trade_date,'YYYYMMDD') d,super_net_1m,
                  completeness_status FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-07-31'""",
        (codes,),
    )
    l2 = {(row["code"], row["d"]): row for row in l2_rows}
    prices, moneyflow = load_market_data(dates, codes)
    signals, data_failures = build_signals(
        dates, codes, scores, l2, moneyflow, prices
    )
    market_regimes = {
        row["d"]: row["regime"] for row in fetchall_dict(
            """SELECT to_char(trade_date,'YYYYMMDD') d,regime
               FROM market_regime_daily
               WHERE trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-07-31'"""
        )
    }
    membership_rows = fetchall_dict(
        """SELECT to_char(trade_date,'YYYYMMDD') d,stock_code,sector_code
           FROM sector_stock_membership_daily
           WHERE sector_type='tushare_industry' AND stock_code=ANY(%s)
             AND trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-07-31'""",
        (codes,),
    )
    stock_sectors = {
        (row["stock_code"], row["d"]): row["sector_code"]
        for row in membership_rows
    }
    sector_regimes = {
        (row["sector_code"], row["d"]): row["regime"]
        for row in fetchall_dict(
            """SELECT to_char(trade_date,'YYYYMMDD') d,sector_code,regime
               FROM sector_regime_daily WHERE sector_type='tushare_industry'
                 AND trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-07-31'"""
        )
    }
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "period": [dates[0], dates[-1]],
        "trade_days": len(dates),
        "universe": "current enabled pool_locked_codes (fixed)",
        "universe_size": len(codes),
        "v52_engine_modified": False,
        "v52_archive_provenance": dict(sorted(defaultdict(int, {
            key: list(provenance.values()).count(key) for key in set(provenance.values())
        }).items())),
        "signal_days": sum(bool(rows) for rows in signals.values()),
        "signals": sum(len(rows) for rows in signals.values()),
        "data_failure_checks": data_failures,
        "assumptions": {
            "entry": "signal D close, buy D+1 open before intraday exits",
            "sale_order": "scheduled exits, opening purchases, then protection on overnight lots",
            "positions": "max 5; each new position targets 15% equity; 100-share lots",
            "exit": "T+1; -7%; +3% arm then prior-known peak -2%; max 10 sessions",
            "costs": {"commission_each_side": BUY_COMMISSION, "stamp_sell": STAMP_DUTY, "slippage_each_side": SLIPPAGE},
            "bias": "fixed current locked universe creates survivorship bias",
        },
        "ZB_only": simulate(dates, signals, prices, {"ZB"}),
        "AB_only": simulate(dates, signals, prices, {"AB"}),
        "AB_only_adaptive_trail_stop": simulate(
            dates, signals, prices, {"AB"}, exit_scheme="adaptive_trail_stop"
        ),
        "ZB_only_adaptive_trail_stop": simulate(
            dates, signals, prices, {"ZB"}, exit_scheme="adaptive_trail_stop"
        ),
        "ZB_plus_AB": simulate(dates, signals, prices, {"ZB", "AB"}),
        "ZB_only_adaptive": simulate(
            dates, signals, prices, {"ZB"}, exit_scheme="adaptive"
        ),
        "ZB_plus_AB_adaptive": simulate(
            dates, signals, prices, {"ZB", "AB"}, exit_scheme="adaptive"
        ),
        "ZB_plus_AB_adaptive_trail": simulate(
            dates, signals, prices, {"ZB", "AB"}, exit_scheme="adaptive_trail"
        ),
        "ZB_plus_AB_adaptive_trail_hold": simulate(
            dates, signals, prices, {"ZB", "AB"}, exit_scheme="adaptive_trail_hold"
        ),
        "ZB_plus_AB_adaptive_trail_stop": simulate(
            dates, signals, prices, {"ZB", "AB"}, exit_scheme="adaptive_trail_stop"
        ),
        "ZB_plus_AB_adaptive_trail_stop_no_extreme": simulate(
            dates, signals, prices, {"ZB", "AB"},
            exit_scheme="adaptive_trail_stop", excluded_bands={"extreme"},
        ),
        "ZB_plus_AB_philosophy": simulate_philosophy(
            dates, signals, prices, scores, l2, market_regimes,
            stock_sectors, sector_regimes,
        ),
        "ZB_plus_AB_effective_overlay": simulate_effective_overlay(
            dates, signals, prices, market_regimes, stock_sectors,
        ),
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 珍宝岛历史规则模拟回放", "", f"区间 {dates[0]}—{dates[-1]}，共 {len(dates)} 个交易日。", "",
        "固定股票池会引入幸存者偏差。下列结果按模型假设计算，未核对实盘成交。", "",
        "先执行前一日安排的开盘退出，再处理开盘买入。盘中退出只卖出隔夜持仓，所得资金不回用于当日开盘。", "",
    ]
    for key, title in (
        ("ZB_only", "ZB早期层（原退出）"),
        ("AB_only", "AB确认层（固定止盈和止损）"),
        ("AB_only_adaptive_trail_stop", "AB确认层（自适应止盈和止损）"),
        ("ZB_only_adaptive_trail_stop", "ZB早期层（自适应止盈和止损）"),
        ("ZB_only_adaptive", "ZB早期层（波动自适应退出）"),
        ("ZB_plus_AB", "ZB+AB整体（原退出）"),
        ("ZB_plus_AB_adaptive_trail", "ZB+AB整体（仅自适应移动止盈）"),
        ("ZB_plus_AB_adaptive_trail_stop", "ZB+AB整体（自适应止盈和止损）"),
        ("ZB_plus_AB_adaptive_trail_stop_no_extreme", "ZB+AB整体（自适应退出+剔除极端波动）"),
        ("ZB_plus_AB_adaptive_trail_hold", "ZB+AB整体（自适应止盈和持有期）"),
        ("ZB_plus_AB_adaptive", "ZB+AB整体（波动自适应退出）"),
        ("ZB_plus_AB_philosophy", "ZB+AB整体（用户仓位理念）"),
        ("ZB_plus_AB_effective_overlay", "ZB+AB整体（自适应退出+轻量理念）"),
    ):
        item = payload[key]
        lines += [f"## {title}", "", "| 月份 | 模拟账户收益 |", "|---|---:|"]
        lines += [f"| {m[:4]}-{m[4:]} | {v:+.3f}% |" for m, v in item["monthly_return_pct"].items()]
        closed = item.get("closed_trades", item.get("closed_cycles"))
        win = item["win_rate"]
        rate = f"{win:.1%}" if win is not None else "暂无已平仓记录"
        lines += [
            "", f"累计模拟收益 {item['total_return_pct']:+.3f}%，最大回撤 {item['max_drawdown_pct']:.3f}%。",
            f"首次建仓 {item['entries']} 次，加仓 {item.get('add_actions', 0)} 次，"
            f"已平仓 {closed} 笔，已平仓胜率 {rate}。", "",
        ]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({k: payload[k] for k in (
        "period", "trade_days", "signals", "ZB_only", "AB_only", "ZB_plus_AB",
        "AB_only_adaptive_trail_stop", "ZB_only_adaptive_trail_stop",
        "ZB_only_adaptive", "ZB_plus_AB_adaptive",
        "ZB_plus_AB_adaptive_trail", "ZB_plus_AB_adaptive_trail_hold",
        "ZB_plus_AB_adaptive_trail_stop", "ZB_plus_AB_philosophy",
        "ZB_plus_AB_effective_overlay",
        "ZB_plus_AB_adaptive_trail_stop_no_extreme"
    )}, ensure_ascii=False))


if __name__ == "__main__":
    main()
