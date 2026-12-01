# -*- coding: utf-8 -*-
"""Small, predeclared comparison of AB intraday gate policies."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.ch_query_gateway import QueryPolicy, create_readonly_client, fetch_five_minute_bars
from core.core_pool_opportunity_monitor import MAX_L2_AGE_SECONDS, MAX_PREVIOUS_CLOSE_DEVIATION
from core.l2_pg import fetchall_dict
from services.ab_intraday_confirmation_backtest import (
    BIG_ORDER_AMOUNT, confirm_one, regular_bucket, simulate,
)
from services.zb_six_month_account_backtest import build_signals, load_market_data, load_scores

OUTPUT = ROOT / "data" / "strategy_replay" / "ab_intraday_gate_comparison.json"
REPORT = OUTPUT.with_suffix(".md")


def open_event(signal, day, bar):
    price = float(bar["open"])
    return {
        **signal, "signal_date": signal["signal_date"], "entry_date": day,
        "confirmation_at": f"{day[:4]}-{day[4:6]}-{day[6:]}T09:30:00+08:00",
        "raw_price": price, "fill_price": price * 1.0005,
        "pct_at_confirmation": (price / float(bar["pre_close"]) - 1) * 100,
        "buy_ratio": 0.0, "big_net": 0.0, "net_5m": 0.0,
        "high_after_entry": float(bar["high"]), "confirmation_rounds": 0,
    }


def risk_veto_event(signal, bars, *, day, daily_bar, negative_limit):
    """Enter at first complete 5m checkpoint unless flow is clearly adverse."""
    pre_close = float(daily_bar.get("pre_close") or 0)
    score_close = float(signal.get("score_close") or 0)
    if pre_close <= 0 or score_close <= 0:
        return None
    if abs(score_close - pre_close) / pre_close > MAX_PREVIOUS_CLOSE_DEVIATION:
        return None
    usable = [bar for bar in bars if regular_bucket(bar["time"])]
    if not usable:
        return None
    # This policy is deliberately fixed at the first completed regular bar;
    # waiting for later flow would recreate the same chase problem.
    bar = usable[0]
    checkpoint = bar["time"] + timedelta(minutes=5)
    latest = bar.get("latest_at")
    age = (checkpoint - latest).total_seconds() if latest else 999999
    transactions = int(bar.get("direction_valid_count") or 0)
    mismatch = int(bar.get("direction_mismatch_count") or 0)
    buy = float(bar.get("buy_amount") or 0)
    sell = float(bar.get("sell_amount") or 0)
    ratio = buy / max(buy + sell, 1.0)
    big_net = float(bar.get("big_buy_amount") or 0) - float(bar.get("big_sell_amount") or 0)
    net5 = buy - sell
    pct = (float(bar["close"]) / pre_close - 1) * 100
    if age > MAX_L2_AGE_SECONDS or transactions < 50 or mismatch > 0 or pct > 5:
        return None
    negatives = sum((ratio < .48, big_net < 0, net5 < 0))
    if negatives >= negative_limit:
        return None
    remaining = [item for item in usable if item["time"] >= bar["time"]]
    return {
        **signal, "entry_date": day, "confirmation_at": checkpoint.isoformat(),
        "raw_price": float(bar["close"]), "fill_price": float(bar["close"]) * 1.0005,
        "pct_at_confirmation": pct, "buy_ratio": ratio,
        "big_net": big_net, "net_5m": net5,
        "high_after_entry": max(float(item["high"]) for item in remaining),
        "confirmation_rounds": 1, "negative_dimensions": negatives,
    }


def build_policy_events(dates, signals, prices):
    policies = {name: defaultdict(list) for name in (
        "no_gate_open", "quality_only_0935", "risk_veto_2of3_0935",
        "risk_veto_3of3_0935", "strict_1pass", "strict_2pass", "strict_3pass",
    )}
    policy = QueryPolicy(batch_size=20, max_execution_time=45, retries=2)
    client = create_readonly_client(policy)
    try:
        for index in range(1, len(dates)):
            signal_day, day = dates[index - 1], dates[index]
            rows = [{**row, "signal_date": signal_day} for row in signals.get(signal_day, []) if row["mode"] == "AB"]
            if not rows:
                continue
            result = fetch_five_minute_bars(
                [row["code"] for row in rows], [day], big_amount=BIG_ORDER_AMOUNT,
                client=client, policy=policy,
            )
            iso = datetime.strptime(day, "%Y%m%d").date().isoformat()
            for signal in rows:
                code = signal["code"]
                daily = prices.get(code, {}).get(day)
                if not daily:
                    continue
                policies["no_gate_open"][day].append(open_event(signal, day, daily))
                bars = result.get(code, {}).get(iso, [])
                for name, negative_limit in (
                    ("quality_only_0935", 4),
                    ("risk_veto_2of3_0935", 2),
                    ("risk_veto_3of3_0935", 3),
                ):
                    event = risk_veto_event(
                        signal, bars, day=day, daily_bar=daily,
                        negative_limit=negative_limit,
                    )
                    if event:
                        policies[name][day].append(event)
                for passes in (1, 2, 3):
                    event, _ = confirm_one(
                        signal, bars, pre_close=float(daily.get("pre_close") or 0),
                        score_close=float(signal.get("score_close") or 0),
                        required_passes=passes,
                    )
                    if event:
                        event["signal_date"] = signal_day; event["entry_date"] = day
                        policies[f"strict_{passes}pass"][day].append(event)
            for per_day in policies.values():
                per_day[day].sort(key=lambda row: (row["confirmation_at"], -row["rank"], row["code"]))
    finally:
        client.disconnect()
    return policies


def compact(result):
    return {key: result[key] for key in (
        "monthly_return_pct", "total_return_pct", "max_drawdown_pct", "entries",
        "closed_trades", "win_rate", "average_hold_sessions", "ending_positions",
    )}


def main():
    dates = [row["d"].strftime("%Y%m%d") for row in fetchall_dict(
        """SELECT DISTINCT trade_date d FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND trade_date BETWEEN DATE '2026-02-02'
           AND DATE '2026-07-31' ORDER BY d"""
    )]
    codes = [row["code"] for row in fetchall_dict(
        "SELECT code FROM pool_locked_codes WHERE enabled ORDER BY priority,code"
    )]
    scores, _, bad = load_scores(dates, set(codes))
    if bad: raise RuntimeError(f"invalid V5.2 archives: {bad}")
    raw = fetchall_dict(
        """SELECT code,to_char(trade_date,'YYYYMMDD') d,super_net_1m,completeness_status
           FROM stock_l2_daily_features_current WHERE source_type='ClickHouse'
             AND code=ANY(%s) AND trade_date BETWEEN DATE '2026-02-02' AND DATE '2026-07-31'""",
        (codes,),
    )
    l2 = {(row["code"], row["d"]): row for row in raw}
    prices, moneyflow = load_market_data(dates, codes)
    signals, failures = build_signals(dates, codes, scores, l2, moneyflow, prices)
    policies = build_policy_events(dates, signals, prices)
    dev_dates = [day for day in dates if day <= "20260529"]
    holdout_dates = [day for day in dates if day >= "20260601"]
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "predeclared_policies": list(policies),
        "development_period": [dev_dates[0], dev_dates[-1]],
        "holdout_period": [holdout_dates[0], holdout_dates[-1]],
        "daily_data_failures": failures,
        "results": {},
    }
    for name, events in policies.items():
        payload["results"][name] = {
            "event_code_dates": sum(len(rows) for rows in events.values()),
            "full": compact(simulate(dates, events, prices)),
            "development": compact(simulate(dev_dates, events, prices)),
            "holdout": compact(simulate(holdout_dates, events, prices)),
        }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    lines = ["# AB盘中门预设策略对照", "", "| 策略 | 全期收益 | 全期回撤 | 成交 | 留出收益 | 留出回撤 | 留出成交 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for name, item in payload["results"].items():
        f, h = item["full"], item["holdout"]
        lines.append(f"| {name} | {f['total_return_pct']:+.3f}% | {f['max_drawdown_pct']:.3f}% | {f['entries']} | {h['total_return_pct']:+.3f}% | {h['max_drawdown_pct']:.3f}% | {h['entries']} |")
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(payload["results"], ensure_ascii=False))


if __name__ == "__main__": main()
