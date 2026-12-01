# -*- coding: utf-8 -*-
"""Replay daily AB -> five-minute L2 gate -> third-pass execution.

The V5.2/V6.2 engines are read-only inputs. Historical intraday direction is
derived from exchange BuyNo/SellNo because ClickHouse does not retain MQTT's
bs_flag; this limitation is recorded explicitly in the result.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.ch_query_gateway import QueryPolicy, create_readonly_client, fetch_five_minute_bars
from core.core_pool_opportunity_monitor import (
    MAX_PREVIOUS_CLOSE_DEVIATION, evaluate_intraday_gate,
)
from core.l2_pg import fetchall_dict
from services.zb_six_month_account_backtest import (
    BUY_COMMISSION, INITIAL_CASH, MAX_POSITIONS, SELL_COMMISSION, SLIPPAGE,
    SLOT_RATIO, STAMP_DUTY, build_signals, commission, load_market_data,
    load_scores,
)

OUTPUT = ROOT / "data" / "strategy_replay" / "ab_intraday_confirmed_backtest.json"
REPORT = OUTPUT.with_suffix(".md")
BIG_ORDER_AMOUNT = 300_000


def regular_bucket(value: datetime) -> bool:
    hm = value.hour * 100 + value.minute
    return (930 <= hm <= 1125 or 1300 <= hm <= 1455) and value.minute % 5 == 0


def same_five_minute_sequence(left: datetime | None, right: datetime) -> bool:
    if left is None:
        return False
    return right - left == timedelta(minutes=5) and not (
        left.hour == 11 and right.hour == 13
    )


def confirm_one(signal: dict, bars: list[dict], *, pre_close: float,
                score_close: float, required_passes: int = 3
                ) -> tuple[dict | None, dict]:
    """Return the first checkpoint reaching three uninterrupted full passes."""
    audit = {"rounds": 0, "passed_rounds": 0, "failure_counts": defaultdict(int)}
    if pre_close <= 0 or score_close <= 0 or abs(score_close - pre_close) / pre_close > MAX_PREVIOUS_CLOSE_DEVIATION:
        audit["failure_counts"]["price_consistency"] += 1
        audit["failure_counts"] = dict(audit["failure_counts"])
        return None, audit

    cumulative = defaultdict(float)
    consecutive = 0
    previous_bucket = None
    previous_net = 0.0
    usable = [bar for bar in bars if regular_bucket(bar["time"])]
    for index, bar in enumerate(usable):
        bucket = bar["time"]
        contiguous = same_five_minute_sequence(previous_bucket, bucket)
        if not contiguous:
            consecutive = 0
            previous_net = 0.0
        for key in ("buy_amount", "sell_amount", "big_buy_amount", "big_sell_amount"):
            cumulative[key] += float(bar.get(key) or 0)
        cumulative["direction_valid_count"] += int(bar.get("direction_valid_count") or 0)
        cumulative["direction_mismatch_count"] += int(bar.get("direction_mismatch_count") or 0)
        current_net = float(bar.get("buy_amount") or 0) - float(bar.get("sell_amount") or 0)
        checkpoint = bucket + timedelta(minutes=5)
        latest = bar.get("latest_at")
        age = (checkpoint - latest).total_seconds() if latest else 999999.0
        pct = (float(bar["close"]) / pre_close - 1) * 100
        evidence = {
            "trans_count": int(cumulative["direction_valid_count"]),
            "direction_valid_count": int(cumulative["direction_valid_count"]),
            "direction_mismatch_count": int(cumulative["direction_mismatch_count"]),
            "buy_amount": cumulative["buy_amount"],
            "sell_amount": cumulative["sell_amount"],
            "big_buy": cumulative["big_buy_amount"],
            "big_sell": cumulative["big_sell_amount"],
            "net_5m": current_net,
            "net_prev_5m": previous_net,
        }
        metrics, failures = evaluate_intraday_gate(l2=evidence, pct=pct, age_seconds=age)
        audit["rounds"] += 1
        if failures:
            consecutive = 0
            for failure in failures:
                audit["failure_counts"][failure] += 1
        else:
            consecutive += 1
            audit["passed_rounds"] += 1
            if consecutive >= max(1, int(required_passes)):
                remaining = [item for item in usable[index:] if item["time"] >= bucket]
                event = {
                    **signal,
                    "confirmation_at": checkpoint.isoformat(),
                    "raw_price": float(bar["close"]),
                    "fill_price": float(bar["close"]) * (1 + SLIPPAGE),
                    "pct_at_confirmation": pct,
                    "buy_ratio": metrics["buy_ratio"],
                    "big_net": metrics["big_buy"] - metrics["big_sell"],
                    "net_5m": current_net,
                    "high_after_entry": max(float(item["high"]) for item in remaining),
                    "confirmation_rounds": consecutive,
                }
                audit["failure_counts"] = dict(audit["failure_counts"])
                return event, audit
        previous_bucket = bucket
        previous_net = current_net
    audit["failure_counts"] = dict(audit["failure_counts"])
    return None, audit


def replay_confirmations(dates, signals, prices):
    events = defaultdict(list)
    audits = defaultdict(int)
    queried_pairs = 0
    policy = QueryPolicy(batch_size=20, max_execution_time=45, retries=2)
    client = create_readonly_client(policy)
    try:
        for index in range(1, len(dates)):
            signal_day, entry_day = dates[index - 1], dates[index]
            daily = [row for row in signals.get(signal_day, []) if row["mode"] == "AB"]
            if not daily:
                continue
            codes = [row["code"] for row in daily]
            queried_pairs += len(codes)
            result = fetch_five_minute_bars(
                codes, [entry_day], big_amount=BIG_ORDER_AMOUNT,
                client=client, policy=policy,
            )
            for signal in daily:
                code = signal["code"]
                daily_bar = prices.get(code, {}).get(entry_day) or {}
                score_close = signal.get("score_close", 0)
                event, audit = confirm_one(
                    signal, result.get(code, {}).get(
                        datetime.strptime(entry_day, "%Y%m%d").date().isoformat(), []
                    ),
                    pre_close=float(daily_bar.get("pre_close") or 0),
                    score_close=float(score_close or 0),
                )
                for reason, count in audit["failure_counts"].items():
                    audits[reason] += count
                if event:
                    event["signal_date"] = signal_day
                    event["entry_date"] = entry_day
                    events[entry_day].append(event)
            events[entry_day].sort(key=lambda row: (row["confirmation_at"], -row["rank"], row["code"]))
    finally:
        client.disconnect()
    return events, dict(audits), queried_pairs


def simulate(dates, events, prices):
    cash, positions, trades = INITIAL_CASH, {}, []
    curve, month_end = [], {}
    event_log = []
    for index, day in enumerate(dates):
        for code, pos in list(positions.items()):
            bar = prices.get(code, {}).get(day)
            if not bar or index <= pos["entry_index"]:
                continue
            profile = pos["exit_profile"]
            hard = pos["entry_price"] * (1 - profile["hard_stop"])
            trail = (pos["peak"] * (1 - profile["trail"])
                     if pos["peak"] >= pos["entry_price"] * (1 + profile["arm"])
                     else None)
            stop = max(hard, trail or 0)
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
                    "code": code, "entry_date": pos["entry_date"],
                    "entry_time": pos["entry_time"], "entry_price": pos["entry_price"],
                    "exit_date": day, "exit_price": exit_price, "reason": reason,
                    "hold_sessions": index - pos["entry_index"], "pnl": pnl,
                    "return_pct": pnl / pos["entry_outlay"] * 100,
                })
                del positions[code]
            else:
                pos["peak"] = max(pos["peak"], bar["high"])

        opening_equity = cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get("open", pos["entry_price"])
            for code, pos in positions.items()
        )
        for event in events.get(day, []):
            code = event["code"]
            if code in positions or len(positions) >= MAX_POSITIONS:
                continue
            price = float(event["fill_price"])
            budget = min(opening_equity * SLOT_RATIO, cash)
            qty = math.floor((budget - 5) / price / 100) * 100
            if qty <= 0:
                continue
            gross = qty * price
            fee = commission(gross, BUY_COMMISSION)
            if gross + fee > cash:
                continue
            cash -= gross + fee
            profile = {**event["exit_profile"], "max_hold": 10}
            positions[code] = {
                "qty": qty, "entry_price": price, "entry_outlay": gross + fee,
                "entry_date": day, "entry_time": event["confirmation_at"],
                "entry_index": index, "peak": max(price, event["high_after_entry"]),
                "exit_profile": profile,
            }
            event_log.append({k: event[k] for k in (
                "code", "signal_date", "entry_date", "confirmation_at", "raw_price",
                "fill_price", "score", "rank", "buy_ratio", "big_net", "net_5m",
            )})

        equity = cash + sum(
            pos["qty"] * prices.get(code, {}).get(day, {}).get("close", pos["entry_price"])
            for code, pos in positions.items()
        )
        curve.append((day, equity)); month_end[day[:6]] = equity

    months, previous = {}, INITIAL_CASH
    for month, equity in sorted(month_end.items()):
        months[month] = round((equity / previous - 1) * 100, 3); previous = equity
    peak = max_dd = 0.0
    for _, equity in curve:
        peak = max(peak, equity); max_dd = min(max_dd, equity / peak - 1)
    return {
        "monthly_return_pct": months,
        "total_return_pct": round((curve[-1][1] / INITIAL_CASH - 1) * 100, 3),
        "max_drawdown_pct": round(max_dd * 100, 3),
        "entries": len(event_log), "closed_trades": len(trades),
        "win_rate": round(sum(row["pnl"] > 0 for row in trades) / len(trades), 4) if trades else None,
        "average_hold_sessions": round(statistics.fmean(row["hold_sessions"] for row in trades), 2) if trades else None,
        "ending_positions": len(positions), "ending_equity": round(curve[-1][1], 2),
        "entry_events": event_log, "trades": trades,
    }


def main() -> int:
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
        raise RuntimeError(f"invalid V5.2 archives: {bad_dates}")
    rows = fetchall_dict(
        """SELECT code,to_char(trade_date,'YYYYMMDD') d,super_net_1m,
                  completeness_status FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-07-31'""", (codes,)
    )
    l2 = {(row["code"], row["d"]): row for row in rows}
    prices, moneyflow = load_market_data(dates, codes)
    signals, data_failures = build_signals(dates, codes, scores, l2, moneyflow, prices)
    events, gate_failures, queried_pairs = replay_confirmations(dates, signals, prices)
    result = simulate(dates, events, prices)
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "period": [dates[0], dates[-1]], "trade_days": len(dates),
        "universe": "current enabled pool_locked_codes (fixed; survivorship bias)",
        "universe_size": len(codes), "daily_ab_signals": sum(
            row["mode"] == "AB" for day in signals.values() for row in day
        ),
        "queried_code_dates": queried_pairs,
        "confirmed_code_dates": sum(len(rows) for rows in events.values()),
        "daily_data_failure_checks": data_failures,
        "intraday_gate_failure_rounds": gate_failures,
        "assumptions": {
            "chain": "daily AB -> next-session five-minute L2 -> third consecutive pass",
            "execution": "third passing checkpoint last trade price + 5bp slippage",
            "direction": "SH TradeBSFlag crosschecked with BuyNo/SellNo; SZ uses BuyNo/SellNo because historical TradeBSFlag is N",
            "session_break": "confirmation count resets across missing buckets and lunch",
            "exit": "T+1 adaptive stop/trailing profile, maximum 10 sessions",
            "costs": {"commission_each_side": BUY_COMMISSION, "stamp_sell": STAMP_DUTY,
                      "slippage_each_side": SLIPPAGE},
        },
        "result": result,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    REPORT.write_text(
        "\n".join([
            "# AB盘中三轮确认历史逐笔回放", "",
            f"区间：{dates[0]}—{dates[-1]}；AB日线信号 {payload['daily_ab_signals']} 个；"
            f"盘中三轮确认 {payload['confirmed_code_dates']} 个。", "",
            "| 月份 | 收益率 |", "|---|---:|",
            *[f"| {m[:4]}-{m[4:]} | {v:+.3f}% |" for m,v in result["monthly_return_pct"].items()],
            "", f"累计收益：{result['total_return_pct']:+.3f}%；最大回撤：{result['max_drawdown_pct']:.3f}%；"
            f"成交 {result['entries']} 次；已平仓胜率：{result['win_rate']}。", "",
            "注意：固定使用当前锁定池，存在幸存者偏差；沪市校验TradeBSFlag与委托序号，深市以委托序号还原方向。",
        ]), encoding="utf-8"
    )
    print(json.dumps({"output": str(OUTPUT), "daily_ab_signals": payload["daily_ab_signals"],
                      "confirmed": payload["confirmed_code_dates"], **result},
                     ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
