# -*- coding: utf-8 -*-
"""Turnover-activity evidence for ZB observation and candidate ordering.

This module is deliberately outside the locked V5.2/V6.2 engines.  It never
opens or closes a gate: complete historical evidence may only change ordering
inside an already selected lane.  Missing evidence has a neutral score.

``relative_turnover_ratio`` is the current turnover rate divided by the
stock's own previous-five-session mean.  At daily close it is a useful
stock-specific activity proxy, but it is not presented as an intraday vendor
``volume_ratio``.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Mapping, Sequence

from core.l2_pg import fetchall_dict


LOOKBACK_DAYS = 60
MIN_HISTORY_DAYS = 20
MAX_ACTIVITY_BONUS = 4.0
HIGH_ACTIVITY_RISK_PENALTY = 4.0


def _day(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def activity_evidence(
    rows: Sequence[Mapping],
    *,
    signal_date: date,
    pma20: float,
    pct_chg: float,
) -> dict:
    """Build neutral-or-supportive evidence from one stock's daily history."""
    by_day = {}
    for row in rows:
        try:
            day = _day(row.get("trade_date"))
            rate = float(row.get("turnover_rate"))
        except (TypeError, ValueError):
            continue
        if day <= signal_date and rate > 0:
            by_day[day] = rate
    ordered = sorted(by_day.items())
    current = by_day.get(signal_date)
    prior = [value for day, value in ordered if day < signal_date][-LOOKBACK_DAYS:]
    neutral = {
        "available": False,
        "history_days": len(prior),
        "turnover_rate": current,
        "relative_turnover_ratio": None,
        "turnover_percentile": None,
        "activity_bonus": 0.0,
        "turnover_risk": False,
        "risk_penalty": 0.0,
        "activity_state": "insufficient_history",
    }
    if current is None or len(prior) < MIN_HISTORY_DAYS:
        return neutral
    previous_five = prior[-5:]
    baseline = sum(previous_five) / len(previous_five)
    if baseline <= 0:
        return neutral
    ratio = current / baseline
    percentile = sum(value <= current for value in prior) / len(prior)

    # Reward paired, non-extreme participation: activity is above the stock's
    # own norm, while avoiding a universal small-cap/large-cap threshold.
    bonus = 0.0
    if percentile >= 0.65 and ratio >= 1.10:
        bonus += min(2.0, max(0.0, (ratio - 1.0) * 1.5))
        if percentile < 0.90:
            bonus += 2.0
        elif percentile < 0.95:
            bonus += 1.0
    bonus = min(MAX_ACTIVITY_BONUS, bonus)

    extreme = percentile >= 0.95 or ratio >= 3.0
    elevated_position = pma20 > 5.0 or pct_chg >= 3.0
    risk = bool(extreme and elevated_position)
    state = (
        "extreme_high_position_risk" if risk
        else "extreme_activity_observe" if extreme
        else "healthy_participation" if bonus > 0
        else "normal_activity"
    )
    return {
        **neutral,
        "available": True,
        "turnover_rate": round(current, 4),
        "relative_turnover_ratio": round(ratio, 4),
        "turnover_percentile": round(percentile, 4),
        "activity_bonus": round(bonus, 4),
        "turnover_risk": risk,
        "risk_penalty": HIGH_ACTIVITY_RISK_PENALTY if risk else 0.0,
        "activity_state": state,
    }


def load_activity_evidence(
    codes: Sequence[str],
    signal_date: str | date,
    positions: Mapping[str, Mapping],
) -> dict[str, dict]:
    """Load compact PG daily rows and calculate stock-specific evidence."""
    normalized = sorted({str(code).split(".")[0][:6] for code in codes if code})
    if not normalized:
        return {}
    day = (
        signal_date if isinstance(signal_date, date)
        else datetime.strptime(str(signal_date).replace("-", ""), "%Y%m%d").date()
    )
    rows = fetchall_dict(
        """WITH ranked AS (
             SELECT code,trade_date,turnover_rate,
                    row_number() OVER (
                      PARTITION BY code ORDER BY trade_date DESC
                    ) AS day_rank
             FROM stock_l2_daily_features_current
             WHERE source_type='ClickHouse' AND code=ANY(%s)
               AND trade_date<=%s AND completeness_status='COMPLETE'
               AND turnover_rate IS NOT NULL AND turnover_rate>0
           )
           SELECT code,trade_date,turnover_rate
           FROM ranked WHERE day_rank<=%s
           ORDER BY code,trade_date""",
        (normalized, day, LOOKBACK_DAYS + 1),
    )
    grouped: dict[str, list[dict]] = {code: [] for code in normalized}
    for row in rows:
        grouped.setdefault(str(row["code"]), []).append(row)
    output = {}
    for code in normalized:
        position = positions.get(code) or {}
        try:
            pma20 = float(position.get("pma20") or 0)
            pct_chg = float(position.get("pct_chg") or position.get("pct") or 0)
        except (TypeError, ValueError):
            pma20 = pct_chg = 0.0
        output[code] = activity_evidence(
            grouped.get(code, []), signal_date=day,
            pma20=pma20, pct_chg=pct_chg,
        )
    return output


def apply_activity_ranking(base_score: float, evidence: Mapping | None) -> float:
    """Adjust ordering only; unavailable evidence is exactly neutral."""
    item = evidence or {}
    return round(
        float(base_score)
        + float(item.get("activity_bonus") or 0)
        - float(item.get("risk_penalty") or 0),
        4,
    )


def confirmed_activity_adjustment(
    evidence: Mapping | None,
    *,
    b_passed: bool,
    ch_passed: bool,
) -> dict:
    """Return a conservative adjustment that requires confirmed flow direction.

    Turnover activity alone is ambiguous.  A positive ordering bonus is only
    valid when both independent historical flow gates agree.  Risk labels are
    retained as evidence, but do not veto or reorder a formally valid row.
    """
    item = dict(evidence or {})
    bonus = float(item.get("activity_bonus") or 0)
    applied = min(2.0, bonus) if b_passed and ch_passed else 0.0
    return {
        **item,
        "raw_activity_bonus": round(bonus, 4),
        "activity_bonus": round(applied, 4),
        "risk_penalty": 0.0,
        "ranking_applied": bool(applied),
        "ranking_reason": (
            "moderate_activity_with_B_and_CH_confirmation"
            if applied else "activity_is_context_only_without_dual_flow_confirmation"
        ),
    }
