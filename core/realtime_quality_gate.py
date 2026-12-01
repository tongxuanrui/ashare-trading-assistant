# -*- coding: utf-8 -*-
"""Per-stock evidence gate for formal realtime snapshots.

The gate never fills missing values with zero and never uses one table-wide
maximum timestamp as evidence for every stock.  It reports explicit evidence
for each code and keeps performance/SLA status separate from data validity.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Mapping, Sequence

import pandas as pd


def bare_code(code: object) -> str:
    return str(code or "").replace(".SH", "").replace(".SZ", "").replace(".XSHG", "").replace(".XSHE", "")


@dataclass(frozen=True)
class QualityPolicy:
    min_daily_rows: int = 20
    max_rt_collection_span_seconds: float = 10.0
    max_l2_age_trading_seconds: float = 30.0
    min_closing_trans_time: time = time(14, 55)
    min_global_coverage_ratio: float = 0.96
    max_completed_daily_rt_deviation_ratio: float = 0.02
    max_previous_daily_rt_deviation_ratio: float = 0.15
    require_order_stream: bool = True
    require_history: bool = True
    require_split_inputs: bool = True


def _parse_datetime(value: object, trade_date: str | None = None) -> datetime | None:
    if value is None or str(value).strip() in ("", "None", "NaT"):
        return None
    raw = str(value).strip()
    candidates = [raw]
    digits = "".join(ch for ch in raw if ch.isdigit())
    if trade_date and len(digits) in (6, 8, 9):
        candidates.append(f"{trade_date} {digits[:2]}:{digits[2:4]}:{digits[4:6]}")
    formats = (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
    )
    for candidate in candidates:
        try:
            parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
            return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            pass
        for fmt in formats:
            try:
                parsed = datetime.strptime(candidate, fmt)
                return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
            except ValueError:
                continue
    return None


def _latest_daily_date(frame: pd.DataFrame | None) -> str | None:
    if frame is None or frame.empty or "trade_date" not in frame:
        return None
    values = [str(value).replace("-", "") for value in frame["trade_date"].dropna().tolist()]
    if not values:
        return None
    value = max(values)
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) >= 8 else value


def _latest_daily_close(frame: pd.DataFrame | None) -> float | None:
    if (
        frame is None
        or frame.empty
        or "trade_date" not in frame
        or "close" not in frame
    ):
        return None
    rows = frame.dropna(subset=["trade_date", "close"]).copy()
    if rows.empty:
        return None
    rows["_normalized_trade_date"] = rows["trade_date"].map(
        lambda value: str(value).replace("-", "")
    )
    try:
        return float(
            rows.sort_values("_normalized_trade_date").iloc[-1]["close"]
        )
    except (TypeError, ValueError):
        return None


def _expected_daily_date(daily: Mapping[str, pd.DataFrame]) -> str | None:
    counts: dict[str, int] = {}
    for frame in daily.values():
        value = _latest_daily_date(frame)
        if value:
            counts[value] = counts.get(value, 0) + 1
    return max(counts, key=lambda item: (counts[item], item)) if counts else None


def _rt_rows(frame: pd.DataFrame) -> dict[str, dict]:
    if frame is None or frame.empty or "ts_code" not in frame:
        return {}
    out: dict[str, dict] = {}
    for _, row in frame.iterrows():
        out[bare_code(row.get("ts_code"))] = row.to_dict()
    return out


def _positive_float(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _daily_rt_consistent(
    *,
    daily_date: str | None,
    daily_close: float | None,
    quote: Mapping | None,
    target_trade_date: str,
    max_completed_deviation_ratio: float,
    max_previous_deviation_ratio: float,
) -> tuple[bool, float | None, str, float | None]:
    """Cross-check raw daily bars against the independent realtime quote.

    During trading, Tushare daily normally ends on the previous completed
    session, so its close is compared with ``rt_k.pre_close``.  Once daily
    already contains the target session, its close is compared with
    ``rt_k.close``.  A deliberately wide 15% previous-close tolerance keeps
    legitimate ex-right adjustments from becoming a system-wide outage while
    still rejecting large anomalies such as 216 versus 168.
    """
    if not daily_date or daily_close is None or not quote:
        return False, None, "missing daily/rt price", None
    target = target_trade_date.replace("/", "-")[:10]
    completed_target = daily_date == target
    reference_field = "close" if completed_target else "pre_close"
    tolerance = (
        max_completed_deviation_ratio
        if completed_target
        else max_previous_deviation_ratio
    )
    reference = _positive_float(quote.get(reference_field))
    if reference is None:
        return False, None, f"missing rt_k.{reference_field}", tolerance
    deviation = abs(daily_close - reference) / reference
    return (
        deviation <= max(0.0, float(tolerance)),
        deviation,
        reference_field,
        tolerance,
    )


def evaluate_snapshot(
    *,
    codes: Sequence[str],
    daily: Mapping[str, pd.DataFrame],
    rt: pd.DataFrame,
    l2_status: Mapping[str, Mapping],
    history: Mapping[str, Mapping],
    splits: Mapping[str, Mapping],
    target_trade_date: str,
    now: datetime,
    phase: str,
    rt_started_at: str,
    rt_completed_at: str,
    policy: QualityPolicy = QualityPolicy(),
) -> dict:
    normalized = [bare_code(code) for code in codes]
    rt_by_code = _rt_rows(rt)
    expected_daily = _expected_daily_date(daily)
    try:
        rt_span = (_parse_datetime(rt_completed_at) - _parse_datetime(rt_started_at)).total_seconds()
    except Exception:
        rt_span = float("inf")
    per_code: dict[str, dict] = {}
    failed: list[str] = []
    for original, code in zip(codes, normalized):
        frame = daily.get(original)
        if frame is None:
            frame = daily.get(code)  # tests and callers may use bare keys
        daily_date = _latest_daily_date(frame)
        daily_close = _latest_daily_close(frame)
        daily_ok = bool(
            frame is not None
            and len(frame) >= policy.min_daily_rows
            and daily_date
            and daily_date == expected_daily
        )
        quote = rt_by_code.get(code)
        pre_close = None if quote is None else quote.get("pre_close")
        pre_close_ok = _positive_float(pre_close) is not None
        (
            price_consistency_ok,
            price_deviation,
            price_reference,
            price_tolerance,
        ) = _daily_rt_consistent(
            daily_date=daily_date,
            daily_close=daily_close,
            quote=quote,
            target_trade_date=target_trade_date,
            max_completed_deviation_ratio=(
                policy.max_completed_daily_rt_deviation_ratio
            ),
            max_previous_deviation_ratio=(
                policy.max_previous_daily_rt_deviation_ratio
            ),
        )
        status = dict(l2_status.get(code) or {})
        trans_date = str(status.get("trans_trade_date") or "") or None
        order_date = str(status.get("order_trade_date") or "") or None
        trans_at = _parse_datetime(status.get("trans_latest_at"), trans_date)
        order_at = _parse_datetime(status.get("order_latest_at"), order_date)
        now_naive = now.replace(tzinfo=None)
        trans_age = (
            max(0.0, (now_naive - trans_at).total_seconds())
            if trans_at is not None
            else None
        )
        order_age = (
            max(0.0, (now_naive - order_at).total_seconds())
            if order_at is not None
            else None
        )
        trans_present = int(status.get("trans_count") or 0) > 0
        order_present = int(status.get("order_count") or 0) > 0
        l2_date_ok = trans_date == target_trade_date and (
            order_date == target_trade_date if policy.require_order_stream else True
        )
        if phase == "trading":
            l2_fresh = bool(
                trans_age is not None
                and trans_age <= policy.max_l2_age_trading_seconds
                and (
                    not policy.require_order_stream
                    or (
                        order_age is not None
                        and order_age <= policy.max_l2_age_trading_seconds
                    )
                )
            )
            freshness_basis = "age_from_snapshot"
        else:
            # A post-close snapshot may be built hours later.  Its evidence is
            # valid when the transaction stream reached the closing window on
            # the target date; wall-clock age after 15:00 is irrelevant.
            l2_fresh = bool(
                trans_at is not None
                and trans_date == target_trade_date
                and trans_at.time() >= policy.min_closing_trans_time
            )
            freshness_basis = "closing_session_coverage"
        history_ok = bool(history.get(code)) if policy.require_history else True
        split_ok = code in splits and splits.get(code) is not None if policy.require_split_inputs else True
        passed = all(
            (
                daily_ok,
                quote is not None,
                pre_close_ok,
                price_consistency_ok,
                rt_span <= policy.max_rt_collection_span_seconds,
                trans_present,
                order_present if policy.require_order_stream else True,
                l2_date_ok,
                l2_fresh,
                history_ok,
                split_ok,
            )
        )
        reasons = []
        checks = {
            "daily_ok": daily_ok,
            "rt_k_ok": quote is not None,
            "pre_close_ok": pre_close_ok,
            "price_consistency_ok": price_consistency_ok,
            "quote_time_ok": rt_span <= policy.max_rt_collection_span_seconds,
            "l2_trans_present": trans_present,
            "l2_order_present": order_present,
            "l2_trade_date_ok": l2_date_ok,
            "l2_freshness_ok": l2_fresh,
            "history_ch_ok": history_ok,
            "split_inputs_ok": split_ok,
        }
        reasons.extend(name for name, ok in checks.items() if not ok)
        per_code[code] = {
            **checks,
            "daily_date": daily_date,
            "expected_daily_date": expected_daily,
            "daily_close": daily_close,
            "pre_close": pre_close,
            "price_reference": price_reference,
            "price_tolerance_ratio": price_tolerance,
            "price_deviation_ratio": (
                round(price_deviation, 6)
                if price_deviation is not None
                else None
            ),
            "l2_trans_trade_date": trans_date,
            "l2_order_trade_date": order_date,
            "l2_trans_latest_at": trans_at.isoformat() if trans_at else None,
            "l2_order_latest_at": order_at.isoformat() if order_at else None,
            "l2_trans_age_seconds": (
                round(trans_age, 3) if trans_age is not None else None
            ),
            "l2_order_age_seconds": (
                round(order_age, 3) if order_age is not None else None
            ),
            "l2_freshness_basis": freshness_basis,
            "failed_checks": reasons,
            "passed": passed,
        }
        if not passed:
            failed.append(code)
    expected_count = len(normalized)
    complete_count = expected_count - len(failed)
    minimum_complete_count = math.ceil(
        expected_count * min(max(policy.min_global_coverage_ratio, 0.0), 1.0)
    )
    coverage_passed = (
        expected_count > 0 and complete_count >= minimum_complete_count
    )
    rt_span_passed = rt_span <= policy.max_rt_collection_span_seconds
    quality_passed = coverage_passed and rt_span_passed
    return {
        "target_trade_date": target_trade_date,
        "expected_count": expected_count,
        "complete_count": complete_count,
        "minimum_complete_count": minimum_complete_count,
        "coverage_ratio": (
            round(complete_count / expected_count, 6)
            if expected_count
            else 0.0
        ),
        "coverage_passed": coverage_passed,
        "failed_codes": failed,
        "per_code": per_code,
        "rt_collection_span_seconds": round(rt_span, 3),
        "rt_span_passed": rt_span_passed,
        "strict_all_codes_passed": not failed,
        "publication_mode": (
            "full"
            if not failed and quality_passed
            else "partial"
            if quality_passed
            else "rejected"
        ),
        "quality_passed": quality_passed,
    }
