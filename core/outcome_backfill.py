# -*- coding: utf-8 -*-
"""T+1/T+3/T+5 outcome backfill for canonical signal events."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Mapping

import pandas as pd

from core.pool_registry import ts_code
from core.signal_event_store import DEFAULT_DB, connect


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _return(end, start):
    end, start = _number(end), _number(start)
    if end is None or start in (None, 0):
        return None
    return (end / start - 1.0) * 100.0


def compute_outcome(
    signal: Mapping,
    daily: pd.DataFrame,
    *,
    estimated_fees_bps: float = 8.0,
    estimated_slippage_bps: float = 10.0,
) -> dict:
    raw = json.loads(signal["raw_result_json"] or "{}")
    signal_close = _number(raw.get("close"))
    if signal_close in (None, 0):
        raise ValueError("signal raw result has no valid close")
    if daily is None or daily.empty or "trade_date" not in daily:
        raise ValueError("daily data is empty")
    frame = daily.copy()
    frame["_date"] = frame["trade_date"].astype(str).str.replace("-", "", regex=False)
    signal_date = str(signal["trade_date"]).replace("-", "")
    frame = frame[frame["_date"] > signal_date].sort_values("_date").reset_index(drop=True)
    if frame.empty:
        return {"status": "pending"}
    first = frame.iloc[0]
    next_open, next_close = _number(first.get("open")), _number(first.get("close"))
    pre_close = _number(first.get("pre_close")) or signal_close
    open_change = _return(next_open, pre_close)
    limit_up = open_change is not None and open_change >= 9.5
    limit_down = open_change is not None and open_change <= -9.5
    amount = _number(first.get("amount"))
    tradable = bool(next_open and (amount is None or amount > 0) and not limit_up and not limit_down)
    result = {
        "result_date": f"{first['_date'][:4]}-{first['_date'][4:6]}-{first['_date'][6:8]}",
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
    gross = result.get("return_close_close_1d")
    result["net_return"] = (
        gross - (estimated_fees_bps + estimated_slippage_bps) / 100.0
        if gross is not None and tradable else None
    )
    result["status"] = "complete" if len(frame) >= 5 else "partial"
    return result


def _fetch_daily(code: str, start: str, end: str) -> pd.DataFrame:
    from core.tushare_proxy import get_proxy
    return get_proxy().daily(ts_code=ts_code(code), start_date=start, end_date=end)


def backfill_due(
    db_path: str = DEFAULT_DB,
    *,
    as_of: date | None = None,
    fetch_daily=_fetch_daily,
    limit: int = 500,
) -> dict:
    as_of = as_of or date.today()
    with connect(db_path) as db:
        rows = db.execute(
            """SELECT e.*,o.status outcome_status FROM signal_events e
               JOIN signal_outcomes o ON o.signal_id=e.signal_id
               WHERE o.status IN ('pending','partial') AND e.trade_date<?
               ORDER BY e.trade_date,e.code LIMIT ?""",
            (as_of.isoformat(), int(limit)),
        ).fetchall()
    stats = {"examined": len(rows), "updated": 0, "pending": 0, "failed": 0}
    for row in rows:
        signal = dict(row)
        start = (datetime.fromisoformat(signal["trade_date"]) + timedelta(days=1)).strftime("%Y%m%d")
        try:
            frame = fetch_daily(signal["code"], start, as_of.strftime("%Y%m%d"))
            outcome = compute_outcome(signal, frame)
            if outcome["status"] == "pending":
                stats["pending"] += 1
                continue
            columns = [
                "result_date", "next_open", "next_close", "return_open_close_1d",
                "return_close_close_1d", "return_3d", "return_5d", "mfe_1d", "mae_1d",
                "mfe_3d", "mae_3d", "tradable_at_open", "limit_up_at_open",
                "limit_down_at_open", "estimated_slippage", "estimated_fees", "net_return", "status",
            ]
            values = [outcome.get(column) for column in columns]
            with connect(db_path) as db:
                db.execute(
                    f"UPDATE signal_outcomes SET {','.join(column+'=?' for column in columns)},error=NULL,filled_at=? WHERE signal_id=?",
                    [*values, datetime.now().astimezone().isoformat(timespec="seconds"), signal["signal_id"]],
                )
                db.commit()
            stats["updated"] += 1
        except Exception as exc:
            stats["failed"] += 1
            with connect(db_path) as db:
                db.execute(
                    "UPDATE signal_outcomes SET error=?,filled_at=? WHERE signal_id=?",
                    (str(exc)[:1000], datetime.now().astimezone().isoformat(timespec="seconds"), signal["signal_id"]),
                )
                db.commit()
    return stats

