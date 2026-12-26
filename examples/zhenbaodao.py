"""Compare four fictional snapshots with the existing Zhenbaodao screening rules.

Run from the project root with python -m examples.zhenbaodao. The sample
starts with prepared scores and flows. It does not run the upstream scorer,
read live market data, publish a pool or submit orders.
"""

from datetime import date

from core import channel_b_scanner as ab
from core import zb_early_observation as early


DATES = ("20260105", "20260106", "20260107")
SCORES = (61, 63, 66)
FLOW = (4, -1, 3)
# Change one input at a time. The last case lacks one day of tick evidence.
CASES = (
    ("甲", 2, (2, -1, 4)),
    ("乙", 2, (-4, 1, -2)),
    ("丙", 12, (2, -1, 4)),
    ("丁", 2, (2, -1, None)),
)


def explain(pma20, tick_nets):
    history = [
        {"trade_date": date.fromisoformat(day).isoformat(), "score": score}
        for day, score in zip(DATES, SCORES, strict=True)
    ]
    daily = {day: {"net": net} for day, net in zip(DATES, FLOW, strict=True)}
    ticks = {
        day: net for day, net in zip(DATES, tick_nets, strict=True) if net is not None
    }
    trend = ab.stable_score_trend(history, required_dates=DATES)
    position = ab.is_low_position({"pma20": pma20, "pct_chg": 1})
    flow = ab.improving_moneyflow(daily, DATES)
    confirmation = ab.confirming_ch_flow(ticks, DATES)
    complete = len(ticks) == len(DATES)
    gates = {
        "A": trend["rising"], "low": position,
        "B": flow["passed"], "CH": confirmation["passed"],
    }
    # The live scanner also checks quotes, snapshot quality and eligibility.
    # This exercise isolates the four checks after those prerequisites.
    if not complete:
        return "数据不足", "逐笔大单资金缺少交易日记录"
    if ab.classify_candidate(SCORES[-1], trend, position) and gates["B"] and gates["CH"]:
        return "AB 候选", "评分趋势、价格位置和两路资金均通过"
    observation = early.classify_early_observation(
        {**gates, "scores": SCORES, "evidence_complete": complete}
    )
    names = {"A": "评分趋势", "low": "价格位置", "B": "日资金流", "CH": "逐笔大单资金"}
    missing = "、".join(names[key] for key, passed in gates.items() if not passed)
    return ("提前观察" if observation else "未入选"), f"{missing}未通过"


def main():
    print("四项选股检查 · 虚构样本，仅供研究")
    print("“AB 候选”表示评分趋势、价格位置、日资金流和大单净额都通过了检查。")
    for name, position, ticks in CASES:
        result, reason = explain(position, ticks)
        print(f"样本{name}  {result}  {reason}")


if __name__ == "__main__":
    main()
