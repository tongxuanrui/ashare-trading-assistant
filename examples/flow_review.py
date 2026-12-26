"""Run independent trading research rules on fictional data without a feed.

Use python -m examples.flow_review [--html var/flow-review.html].
These examples share no candidate state and never issue trading instructions.
"""

import argparse
from datetime import datetime
from html import escape
from pathlib import Path
from string import Template

import numpy as np

from core.ab_outcome_store import evaluate_observation
from core.core_pool_opportunity_monitor import evaluate_intraday_gate
from core.heuristic_engine.engine import evaluate
from examples.intraday_rise import CASES, inspect_snapshot
from services.hidden_accum_shadow import is_vetoed, score_row
from youzi.rules.zhuli_radar import _micro


def quiet_market(other_net):
    """One turnover snapshot with a flat price and twenty earlier sessions."""
    feature = dict(turn=1.2, pct=0.0, amount=100_000_000, net_active=3_000_000,
                   sm_net=other_net, big_net=3_000_000 - other_net)
    day = "2026-01-05"
    row = score_row(feature, [2.0] * 20 + [feature["turn"]], np.full(250, 10.0), {day: 249}, day)
    return row["tier"], is_vetoed(row, feature, 10_000_000)


def check_order_flow(trade_ratio):
    return evaluate(
        {"direction": "buy", "l2_order_ratio": 1.3, "l2_trans_ratio": trade_ratio},
        observe_only=True,
    )


def check_recovery(recent, *, age=2, conflicts=0):
    """Amounts in yuan. Vary only the two-window split, holding totals fixed."""
    return evaluate_intraday_gate(
        l2=dict(
            buy_amount=60_000_000, sell_amount=40_000_000,
            big_buy=25_000_000, big_sell=18_000_000,
            trans_count=1000, direction_valid_count=1000,
            direction_mismatch_count=conflicts, net_prev_5m=-4_000_000, net_5m=recent,
        ),
        pct=4.0, age_seconds=age,
    )


def price_path(low, *, missing_day=None):
    """Evaluate only after the three later sessions. Prices never enter the screens."""
    days = ("2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08")
    bars = [
        dict(trade_date=d, open=10, high=10.25, low=lo, close=close, vol=1000, amount=10000)
        for d, lo, close in zip(days, (9.90, low, 9.99, 9.99), (10, 10.02, 10.08, 10.20), strict=True)
        if d != missing_day
    ]
    return evaluate_observation(
        dict(signal_date=days[0], horizon=3, published_at=days[0] + "T16:30:00+08:00",
             cohort="HISTORICAL", benchmark_code="DEMO"),
        calendar=[dict(cal_date=d, is_open=1) for d in days],
        daily=bars,
        adjustments=[dict(trade_date=d, adj_factor=1.0) for d in days],
        benchmark=[dict(trade_date=d, open=100, close=101 if d == days[-1] else 100) for d in days],
        as_of=datetime.fromisoformat(days[-1] + "T16:30:00+08:00"),
    )


def review():
    quiet = []
    for net in (2_000_000, 1_000_000):
        tier, excluded = quiet_market(net)
        quiet.append(f"中小单净买 {net // 10000} 万元，{'排除' if excluded else tier + ' 档观察'}")
    order = []
    for ratio in (0.7, 0.8):
        hit = "R-K10" in check_order_flow(ratio)["vetoed_by"]
        order.append(f"成交买卖比 {ratio}，{'触发' if hit else '未触发'}背离提示")
    radar = [
        f"当日 {change:+.1f}%  ·  {_micro(60_000_000, -15_000_000, change)}"
        for change in (1.0, -1.1)
    ]
    windows = []
    for recent in (200, 400, 500):
        data, reasons = check_recovery(recent * 10000)
        total = (data["net_prev_5m"] + data["net_5m"]) / 10000
        windows.append((recent, f"{total:+.0f}" if total else "0",
                        "通过" if not reasons else "未通过"))
    outcomes = []
    for low in (9.96, 9.40):
        outcome = price_path(low)
        if outcome["status"] != "COMPLETE":
            raise ValueError(outcome["reason"])
        m = outcome["metrics"]
        outcomes.append((
            f"{low:.2f}", f"{m['next_open_path_mae_pct']:+.1f}%",
            f"{m['next_open_to_target_close_observation_pct']:+.1f}%",
        ))
    distribution = []
    for sample in CASES[1:3]:
        label, warnings = inspect_snapshot(sample)
        distribution.append(
            f"大单净额 {sample.big_net_amt / 10000:+.0f} 万元，成交标签为「{label}」。"
            f"独立提示有{'、'.join(warnings)}。"
        )
    return quiet, order, radar, windows, outcomes, distribution


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, help="Save a standalone Chinese report")
    args = parser.parse_args()
    quiet, order, radar, windows, outcomes, distribution = review()
    print("资金行为复盘 · 独立虚构样本，仅供研究")
    print("股价横盘，主动净买 300 万元。", *quiet, sep="\n  ")
    print("委托买卖量比 1.3。", *order, sep="\n  ")
    print("股价涨 4%，开盘以来整体净卖 1500 万元。", *distribution, sep="\n  ")
    print("盘后雷达标签举例，大单净买 6000 万元，其他成交净卖 7500 万元。", *radar, sep="\n  ")
    print("前 5 分钟净卖 400 万元。")
    for recent, total, result in windows:
        print(f"  后 5 分钟净买 {recent} 万元，合计 {total} 万元，短时检查{result}")
    for low, worst, change in outcomes:
        print(f"  次日开盘 10 元，三天内最低 {low} 元（{worst}），第三天收盘 {change}")
    print("标签无法确认交易者身份。后续价格只用于复核，不代表成交收益。")
    if args.html:
        if args.html.suffix.lower() != ".html":
            parser.error("choose an .html file")
        template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(template.substitute(
            quiet="".join(f"<li>{escape(s)}</li>" for s in quiet),
            order="".join(f"<li>{escape(s)}</li>" for s in order),
            distribution="".join(f"<li>{escape(s)}</li>" for s in distribution),
            radar="".join(f"<li>{escape(s)}</li>" for s in radar),
            windows="".join(
                f"<tr><td>+{recent} 万</td><td>{total} 万</td><td>{escape(result)}</td></tr>"
                for recent, total, result in windows
            ),
            outcomes="".join(
                f"<tr><td>{low} 元</td><td>{worst}</td><td>{change}</td></tr>"
                for low, worst, change in outcomes
            ),
        ), encoding="utf-8")
        print(args.html.resolve())


if __name__ == "__main__":
    main()
