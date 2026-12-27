# -*- coding: utf-8 -*-
"""Returns for the first, third and fifth observed bars after a signal."""
from __future__ import annotations

import json
import math
import re
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from typing import Iterable, Mapping

import pandas as pd

from core.pool_registry import ts_code
from core.signal_event_store import DEFAULT_DB, EXCHANGE_TZ, connect

NET_RETURN_BASIS = "next_open_to_close_after_costs"


def _number(value, field: str, *, allow_zero: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = float("nan")
    if pd.api.types.is_bool(value) or not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        bound = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{field} must be {bound} and finite")
    return number


def _trade_date(value) -> date:
    # SQLite returns text, PostgreSQL returns date, and providers often use YYYYMMDD.
    if isinstance(value, datetime):
        value = value.date()
    text = str(value)
    if not re.fullmatch(r"\d{4}(?:-\d{2}-\d{2}|\d{4})", text):
        raise ValueError("trade_date must be YYYY-MM-DD or YYYYMMDD")
    return date.fromisoformat(text)


def _check_instrument(daily: pd.DataFrame, signal_code) -> None:
    columns = [c for c in daily.columns if str(c).casefold() in {"code", "ts_code"}]
    if not columns:
        return
    codes, exchanges = set(), set()
    for value in ([signal_code] if signal_code is not None else []) + [
        value for column in columns for value in daily[column]
    ]:
        match = re.fullmatch(r"([0-9]{6})(?:\.(SH|SZ|BJ|XSHG|XSHE))?", str(value).strip().upper())
        if not match:
            raise ValueError("expected a six-digit stock code with optional exchange suffix")
        code, exchange = match.groups()
        codes.add(code)
        if exchange:
            exchanges.add({"XSHG": "SH", "XSHE": "SZ"}.get(exchange, exchange))
        if len(codes) > 1 or len(exchanges) > 1:
            raise ValueError("daily data must contain one stock code matching the signal")


def _validated_bars(daily: pd.DataFrame, signal_code=None) -> pd.DataFrame:
    prices = ("open", "close", "high", "low", "pre_close")
    if daily is None or daily.empty:
        raise ValueError("daily data is empty")
    if missing := {"trade_date", *prices, "amount"}.difference(daily.columns):
        raise ValueError(f"missing price columns: {', '.join(sorted(missing))}")
    _check_instrument(daily, signal_code)
    frame = daily.copy()
    frame["_date"] = frame["trade_date"].map(lambda value: _trade_date(value).isoformat())
    if frame["_date"].duplicated().any():
        raise ValueError("expected one data row per trading date")
    for field in (*prices, "amount"):
        frame[field] = [
            _number(value, f"{day} {field}", allow_zero=field == "amount")
            for day, value in zip(frame["_date"], frame[field])
        ]
    inconsistent = (
        (frame["low"] > frame[["open", "close"]].min(axis=1))
        | (frame["high"] < frame[["open", "close"]].max(axis=1))
    )
    if inconsistent.any():
        day = frame.loc[inconsistent, "_date"].iloc[0]
        raise ValueError(f"{day} open and close must lie between low and high")
    return frame.sort_values("_date")


def _return(end, start):
    change = (float(end) / float(start) - 1.0) * 100.0
    if not math.isfinite(change):
        raise ValueError("price return is not finite")
    return change


def estimated_open_close_change(next_open, next_close, fees_bps, slippage_bps) -> float:
    """Percent change after estimated costs, excluding the pre-open gap."""
    opening = Decimal(str(_number(next_open, "next open")))
    close = Decimal(str(_number(next_close, "next close")))
    fees = Decimal(str(_number(fees_bps, "fees", allow_zero=True)))
    slippage = Decimal(str(_number(slippage_bps, "slippage", allow_zero=True)))
    change = float((close - opening) * 100 / opening - (fees + slippage) / 100)
    if not math.isfinite(change):
        raise ValueError("net return is not finite")
    return change


def compute_outcome(
    signal: Mapping,
    daily: pd.DataFrame,
    *,
    estimated_fees_bps: float = 8.0,
    estimated_slippage_bps: float = 10.0,
    as_of: date | None = None,
    trading_dates: Iterable[str | date] | None = None,
) -> dict:
    raw = json.loads(signal["raw_result_json"] or "{}")
    signal_close = _number(raw.get("close"), "signal close")
    estimated_fees_bps = _number(estimated_fees_bps, "fees", allow_zero=True)
    estimated_slippage_bps = _number(estimated_slippage_bps, "slippage", allow_zero=True)
    signal_date = _trade_date(signal["trade_date"]).isoformat()
    frame = _validated_bars(daily, signal["code"] if "code" in signal.keys() else None)
    if as_of is not None:
        frame = frame[frame["_date"] <= as_of.isoformat()]
    frame = frame[frame["_date"] > signal_date].head(5)
    observed = frame["_date"].tolist()
    # A weekend, holiday, suspension and a missing bar cannot be distinguished from prices alone.
    if trading_dates is not None:
        sessions = sorted(_trade_date(day).isoformat() for day in trading_dates)
        if len(sessions) != len(set(sessions)) or signal_date not in sessions:
            raise ValueError("calendar must contain unique trading dates including the signal date")
        start = sessions.index(signal_date) + 1
        expected = sessions[start:start + 5]
        if len(expected) != 5:
            raise ValueError("calendar needs five trading dates after the signal")
        for actual, required in zip(observed, expected):
            if actual != required:
                raise ValueError(f"calendar mismatch: expected {required}, got {actual}")
    coverage = {
        "window_basis": "trading_calendar" if trading_dates is not None else "observed_rows",
        "observation_dates": observed,
        "calendar_verified": trading_dates is not None and bool(observed),
    }
    if frame.empty:
        return {**coverage, "status": "pending"}
    first = frame.iloc[0]
    next_open, next_close = float(first["open"]), float(first["close"])
    # Compare the inclusive research thresholds without rounding a floating-point ratio.
    opening = Decimal(str(next_open))
    previous = Decimal(str(first["pre_close"]))
    limit_up = opening * 1000 >= previous * 1095
    limit_down = opening * 1000 <= previous * 905
    tradable = first["amount"] > 0 and not limit_up and not limit_down
    result = {
        **coverage,
        "result_date": first["_date"],
        "next_open": next_open,
        "next_close": next_close,
        "return_open_close_1d": _return(next_close, next_open),
        "return_close_close_1d": _return(next_close, signal_close),
        "mfe_1d": _return(first.get("high"), next_open),
        "mae_1d": _return(first.get("low"), next_open),
        "tradable_at_open": int(tradable),
        "limit_up_at_open": int(limit_up),
        "limit_down_at_open": int(limit_down),
        "estimated_slippage": estimated_slippage_bps,
        "estimated_fees": estimated_fees_bps,
    }
    if len(frame) >= 3:
        first3 = frame.iloc[:3]
        result["return_3d"] = _return(first3.iloc[-1].get("close"), signal_close)
        result["mfe_3d"] = _return(first3["high"].max(), next_open)
        result["mae_3d"] = _return(first3["low"].min(), next_open)
    if len(frame) >= 5:
        result["return_5d"] = _return(frame.iloc[4].get("close"), signal_close)
    result["net_return_basis"] = NET_RETURN_BASIS
    result["net_return"] = estimated_open_close_change(
        next_open, next_close, estimated_fees_bps, estimated_slippage_bps
    ) if tradable else None
    result["status"] = "complete" if len(frame) >= 5 else "partial"
    return result


def _fetch_daily(code: str, start: str, end: str) -> pd.DataFrame:
    from core.tushare_proxy import get_proxy
    # The proxy otherwise keeps only the latest 60 rows, dropping older signals' first bars.
    return get_proxy().daily(ts_code=ts_code(code), start_date=start, end_date=end, limit=None)


_OUTCOME_FIELDS = (
    "result_date", "next_open", "next_close", "return_open_close_1d",
    "return_close_close_1d", "return_3d", "return_5d", "mfe_1d", "mae_1d",
    "mfe_3d", "mae_3d", "tradable_at_open", "limit_up_at_open",
    "limit_down_at_open", "estimated_slippage", "estimated_fees", "net_return", "status",
)


def _record_attempt(db_path, signal_id, *, outcome=None, error=None):
    """Record the attempt even when a window is pending, so short batches rotate."""
    columns = _OUTCOME_FIELDS if outcome is not None else ()
    updates = [f"{column}=?" for column in columns] + ["error=?", "filled_at=?"]
    values = [outcome.get(column) for column in columns]
    with closing(connect(db_path)) as db:
        db.execute(
            f"UPDATE signal_outcomes SET {','.join(updates)} WHERE signal_id=?",
            [*values, error, datetime.now(EXCHANGE_TZ).isoformat(timespec="microseconds"), signal_id],
        )
        db.commit()


def backfill_due(
    db_path: str = DEFAULT_DB,
    *,
    as_of: date | None = None,
    fetch_daily=_fetch_daily,
    limit: int = 500,
) -> dict:
    as_of = as_of or datetime.now(EXCHANGE_TZ).date()
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    with closing(connect(db_path)) as db:
        rows = db.execute(
            """SELECT e.*,o.status outcome_status FROM signal_events e
               JOIN signal_outcomes o ON o.signal_id=e.signal_id
               WHERE o.status IN ('pending','partial') AND e.trade_date<?
               ORDER BY CASE WHEN o.filled_at IS NULL THEN 0 ELSE 1 END,
                        o.filled_at,e.trade_date,e.code,e.signal_id LIMIT ?""",
            (as_of.isoformat(), limit),
        ).fetchall()
    stats = {"examined": len(rows), "updated": 0, "pending": 0, "failed": 0}

    # Select the least recently attempted rows first, then share a single price
    # response across that batch's tags for a given signal date and stock.
    def stock_day(row):
        return row["trade_date"], row["code"]

    for (trade_date, code), signals in groupby(sorted(rows, key=stock_day), key=stock_day):
        try:
            start = (_trade_date(trade_date) + timedelta(days=1)).strftime("%Y%m%d")
            frame = fetch_daily(code, start, as_of.strftime("%Y%m%d"))
        except Exception as exc:
            for signal in signals:
                _record_attempt(db_path, signal["signal_id"], error=str(exc)[:1000])
                stats["failed"] += 1
            continue
        for signal in signals:
            try:
                outcome = compute_outcome(dict(signal), frame, as_of=as_of)
            except Exception as exc:
                _record_attempt(db_path, signal["signal_id"], error=str(exc)[:1000])
                stats["failed"] += 1
                continue
            if outcome["status"] == "pending":
                # A missing refresh must not make a stale partial result eligible again.
                reason = "no observations available on refresh" if signal["outcome_status"] == "partial" else None
                _record_attempt(db_path, signal["signal_id"], error=reason)
                stats["pending"] += 1
            else:
                _record_attempt(db_path, signal["signal_id"], outcome=outcome)
                stats["updated"] += 1
    return stats

