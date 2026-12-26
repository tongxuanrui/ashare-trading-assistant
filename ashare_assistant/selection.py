"""Explain a single supplied snapshot against the Zhenbaodao screening gates."""

from decimal import Decimal

from core import channel_b_scanner as ab
from core import zb_early_observation as early


def _flow_check(rows, field, dates):
    # Both screens test signs only. Use integer fen so a balanced sum of yuan
    # amounts such as 0.10 + 0.20 - 0.30 is not mistaken for a positive flow.
    amounts = {r["date"]: round(Decimal(str(r[field])) * 100) for r in rows}
    if field == "daily_net":
        result = ab.improving_moneyflow({d: {"net": n} for d, n in amounts.items()}, dates)
        days = result["buy_days"]
    else:
        result = ab.confirming_ch_flow(amounts, dates)
        days = result["positive_days"]
    total = Decimal(sum(amounts.values())) / 100
    if abs(total) >= 10_000 and total % 100 == 0:
        amount = f"{total / 10_000:+,.2f} 万元"
    else:
        amount = f"{total:+,.2f} 元" if total else "0 元"
    prefix = "单笔达到 100 万元的成交，" if field == "large_net" else ""
    return result["passed"], f"{prefix}3 天中有 {days} 天净买，合计 {amount}。要求至少 2 天净买且合计为正。"


def evaluate_selection(snapshot: dict) -> dict:
    """Apply the existing pure rules to validated, chronological daily data.

    The caller supplies up to three consecutive sessions ending on the report
    date, with both net amounts in yuan. No price feed, exchange calendar,
    eligibility check, ranking or publication is performed here.
    """
    rows = snapshot["history"]
    dates = [r["date"] for r in rows]
    close = Decimal(str(snapshot["close"]))
    ma20 = Decimal(str(snapshot["ma20"]))
    deviation = (close - ma20) * 100 / ma20
    change = snapshot["change_pct"]
    tier = ab.position_tier({"pma20": deviation, "pct_chg": change})
    price = f"当日涨跌 {change:+.2f}%，相对 20 日均线 {deviation:+.2f}%。"
    if tier:
        if tier == "core":
            price += f"在均线上下 {ab.CORE_ABS_PMA20:g}% 的核心区间内。"
        else:
            price += f"在扩展区间内，正式筛选时排名分会减 {ab.EXPANDED_POSITION_RANK_PENALTY:g} 分。"
    else:
        if change > ab.MAX_DAILY_PCT:
            price += f"当日涨幅超过 {ab.MAX_DAILY_PCT:g}%。"
        if abs(deviation) > ab.MAX_ABS_PMA20:
            price += f"偏离均线超过 {ab.MAX_ABS_PMA20:g}%。"

    def missing(field):
        if len(rows) != 3:
            return f"需要 3 个交易日，当前有 {len(rows)} 个。"
        if dates != sorted(set(dates)) or dates[-1] != snapshot["date"]:
            return "请按时间顺序提供截至报告日的 3 个不同交易日。"
        absent = [r["date"] for r in rows if r.get(field) is None]
        return f"缺少 {'、'.join(absent)} 的数据。" if absent else None

    scores = [r.get("score") for r in rows]
    trend = ab.stable_score_trend(
        [{"trade_date": r["date"], "score": r.get("score")} for r in rows], required_dates=dates,
    )
    score_gap = missing("score")
    if score_gap:
        score_pass, score_detail = None, score_gap
    else:
        floor = ab.CONFIRMED_SCORE_FLOOR
        score_pass = trend["rising"] and scores[-1] >= floor
        score_detail = " → ".join(f"{s:g}" for s in scores)
        score_detail += "。所给 3 日评分未下降，最新分高于首日。" if trend["rising"] else "。所给 3 日未稳定上升。"
        if scores[-1] < floor:
            score_detail += f"最新评分低于 {floor:g} 分。"

    checks = [
        {"name": "评分趋势", "passed": score_pass, "detail": score_detail},
        {"name": "价格位置", "passed": tier is not None, "detail": price},
    ]
    for field, name in (("daily_net", "日资金流"), ("large_net", "逐笔大单净额")):
        gap = missing(field)
        passed, detail = (None, gap) if gap else _flow_check(rows, field, dates)
        checks.append({"name": name, "passed": passed, "detail": detail})

    def outcome(status, label, reason, path=None):
        return {
            "status": status, "label": label, "reason": reason, "checks": checks,
            "position_tier": tier, "observation_path": path,
        }

    unavailable = [item["name"] for item in checks if item["passed"] is None]
    if unavailable:
        return outcome("insufficient", "数据不足", f"{'、'.join(unavailable)}缺少数据，暂不归入候选或观察。")

    daily, large = checks[2]["passed"], checks[3]["passed"]
    if ab.classify_candidate(scores[-1], trend, tier is not None) and daily and large:
        return outcome("candidate", "符合 AB 条件", "评分稳步上升，价格在范围内，两路资金均通过。仅核对本次快照。")
    observation = early.classify_early_observation({
        "scores": scores, "A": trend["rising"], "low": tier is not None,
        "B": daily, "CH": large, "evidence_complete": True,
    })
    failed = "、".join(item["name"] for item in checks if not item["passed"])
    if observation:
        why = "评分趋势和一路资金通过" if trend["rising"] else (
            f"最新评分回升 {observation['turn_points']:g} 分，至少一路资金通过"
        )
        return outcome("watch", "提前观察", f"{why}，但{failed}未通过。", observation["path"])
    return outcome("excluded", "未入选", f"{failed}未通过，也未达到提前观察条件。")
