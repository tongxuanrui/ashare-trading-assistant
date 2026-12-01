# -*- coding: utf-8 -*-
"""Persistent live implementation of the proven AB adaptive exit profile.

The profile mirrors ``AB_only_adaptive_trail_stop`` in
``services/zb_six_month_account_backtest.py``.  It never submits broker
orders; it only returns an audited holding-risk alert to ``position_monitor``.
"""
from __future__ import annotations

import logging
import statistics
import threading
from datetime import date, datetime, timedelta
from typing import Mapping, Sequence

from core.l2_pg import connection, fetchone_dict


logger = logging.getLogger("adaptive_exit")

SCHEMA = """
CREATE TABLE IF NOT EXISTS position_adaptive_exit_state (
  owner text NOT NULL,
  code text NOT NULL,
  entry_date date NOT NULL,
  entry_date_reliable boolean NOT NULL DEFAULT false,
  entry_price double precision NOT NULL,
  quantity integer NOT NULL,
  band text NOT NULL,
  atr_pct double precision NOT NULL,
  arm_pct double precision NOT NULL,
  trail_pct double precision NOT NULL,
  hard_stop_pct double precision NOT NULL,
  max_hold_sessions integer NOT NULL DEFAULT 10,
  peak_price double precision NOT NULL,
  profile_as_of date,
  source text NOT NULL,
  hard_stop_alert_date date,
  trail_alert_peak double precision,
  max_hold_alert_date date,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(owner, code)
);
CREATE INDEX IF NOT EXISTS idx_position_adaptive_exit_active
  ON position_adaptive_exit_state(updated_at DESC);
"""

_schema_ready = False
_schema_lock = threading.Lock()
_session_cache: dict[tuple[date, date], int] = {}


def bare_code(value: object) -> str:
    return str(value or "").split(".")[0][:6]


def parse_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        try:
            return datetime.strptime(text.replace("-", ""), "%Y%m%d").date()
        except ValueError:
            return None


def ensure_schema() -> None:
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute(SCHEMA)
        _schema_ready = True


def volatility_profile(ranges: Sequence[float]) -> dict:
    """Use the exact four volatility bands from the +19.578% replay."""
    clean = [float(value) for value in ranges if value is not None]
    atr = statistics.median(clean) if clean else 4.0
    if atr <= 2.5:
        return {
            "band": "low", "atr_pct": atr, "arm_pct": .03,
            "trail_pct": .02, "hard_stop_pct": .055,
            "max_hold_sessions": 10,
        }
    if atr <= 4.5:
        return {
            "band": "medium", "atr_pct": atr, "arm_pct": .045,
            "trail_pct": .03, "hard_stop_pct": .07,
            "max_hold_sessions": 10,
        }
    if atr <= 7.0:
        return {
            "band": "high", "atr_pct": atr, "arm_pct": .06,
            "trail_pct": .045, "hard_stop_pct": .09,
            "max_hold_sessions": 10,
        }
    return {
        "band": "extreme", "atr_pct": atr, "arm_pct": .08,
        "trail_pct": .06, "hard_stop_pct": .10,
        "max_hold_sessions": 10,
    }


def profile_from_daily_rows(rows: Sequence[Mapping], entry_date: date) -> tuple[dict, date | None]:
    """Freeze the profile from the last 20 completed bars before entry."""
    prior = []
    for row in rows:
        trade_date = parse_date(row.get("trade_date"))
        if trade_date is None or trade_date >= entry_date:
            continue
        try:
            high = float(row.get("high") or 0)
            low = float(row.get("low") or 0)
            pre_close = float(row.get("pre_close") or 0)
        except (TypeError, ValueError):
            continue
        if high <= 0 or low <= 0 or pre_close <= 0:
            continue
        true_range = max(high - low, abs(high - pre_close), abs(low - pre_close))
        prior.append((trade_date, true_range / pre_close * 100))
    prior.sort(key=lambda item: item[0])
    selected = prior[-20:]
    profile = volatility_profile([item[1] for item in selected])
    profile["sample_count"] = len(selected)
    return profile, (selected[-1][0] if selected else None)


def _daily_rows(pro, code: str, start: date, end: date) -> list[dict]:
    ts_code = bare_code(code) + (".SH" if bare_code(code).startswith("6") else ".SZ")
    frame = pro.daily(
        ts_code=ts_code,
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
        fields="ts_code,trade_date,high,low,close,pre_close",
    )
    if frame is None or frame.empty:
        return []
    return list(frame.to_dict("records"))


def _market_context(pro, code: str, entry_date: date, today: date, current_price: float) -> tuple[dict, date | None, float]:
    # ``daily`` is never trusted as an intraday quote.  Only completed bars
    # through yesterday may seed the frozen profile and historical peak; the
    # current price comes exclusively from rt_k in position_monitor.
    rows = _daily_rows(
        pro, code, entry_date - timedelta(days=100), today - timedelta(days=1)
    )
    profile, profile_as_of = profile_from_daily_rows(rows, entry_date)
    if int(profile.pop("sample_count", 0)) < 20:
        raise RuntimeError(f"{code} has fewer than 20 completed bars for ATR")
    peak = max(float(current_price), 0.0)
    for row in rows:
        trade_date = parse_date(row.get("trade_date"))
        if trade_date is None or trade_date < entry_date or trade_date > today:
            continue
        try:
            peak = max(peak, float(row.get("high") or 0))
        except (TypeError, ValueError):
            continue
    return profile, profile_as_of, peak


def _trading_sessions_elapsed(pro, entry_date: date, today: date) -> int:
    """Match replay indexing: entry session is zero, following sessions count."""
    key = (entry_date, today)
    if key in _session_cache:
        return _session_cache[key]
    if today <= entry_date:
        _session_cache[key] = 0
        return 0
    try:
        frame = pro.trade_cal(
            exchange="SSE",
            start_date=(entry_date + timedelta(days=1)).strftime("%Y%m%d"),
            end_date=today.strftime("%Y%m%d"),
            is_open="1",
            fields="cal_date,is_open",
        )
        count = int(len(frame)) if frame is not None else 0
    except Exception:
        from core.trading_calendar import TRADING_DAYS_2026

        cursor, count = entry_date + timedelta(days=1), 0
        while cursor <= today:
            count += cursor.isoformat() in TRADING_DAYS_2026
            cursor += timedelta(days=1)
    _session_cache[key] = count
    return count


def evaluate_exit(state: Mapping, current_price: float, held_sessions: int, now: datetime) -> dict:
    """Pure threshold evaluation. Peak updates use only prices already observed."""
    entry_price = float(state["entry_price"])
    prior_peak = max(float(state.get("peak_price") or entry_price), entry_price)
    current_price = float(current_price)
    peak = max(prior_peak, current_price)
    hard_line = entry_price * (1 - float(state["hard_stop_pct"]))
    armed = peak >= entry_price * (1 + float(state["arm_pct"]))
    trail_line = peak * (1 - float(state["trail_pct"])) if armed else None

    reason = None
    trigger = None
    # Replay exits at max(hard stop, armed trailing line).  When both are
    # crossed, attribute the event to the higher protective threshold.
    if (
        trail_line is not None
        and trail_line >= hard_line
        and current_price <= trail_line
    ):
        reason, trigger = "adaptive_trailing_profit", trail_line
    elif current_price <= hard_line:
        reason, trigger = "adaptive_hard_stop", hard_line
    elif (
        bool(state.get("entry_date_reliable"))
        and held_sessions >= int(state.get("max_hold_sessions") or 10)
        and now.hour * 100 + now.minute >= 1450
    ):
        reason, trigger = "max_hold_10_sessions", current_price
    return {
        "reason": reason,
        "trigger_price": trigger,
        "hard_stop_price": hard_line,
        "trail_price": trail_line,
        "armed": armed,
        "peak_price": peak,
        "held_sessions": held_sessions,
    }


def _load_state(owner: str, code: str) -> dict | None:
    ensure_schema()
    return fetchone_dict(
        "SELECT * FROM position_adaptive_exit_state WHERE owner=%s AND code=%s",
        (owner, bare_code(code)),
    )


def _save_state(state: Mapping) -> None:
    columns = (
        "owner", "code", "entry_date", "entry_date_reliable", "entry_price",
        "quantity", "band", "atr_pct", "arm_pct", "trail_pct",
        "hard_stop_pct", "max_hold_sessions", "peak_price", "profile_as_of",
        "source", "hard_stop_alert_date", "trail_alert_peak",
        "max_hold_alert_date",
    )
    values = tuple(state.get(column) for column in columns)
    updates = ",".join(
        f"{column}=EXCLUDED.{column}" for column in columns[2:]
    )
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""INSERT INTO position_adaptive_exit_state({','.join(columns)})
                    VALUES({','.join(['%s'] * len(columns))})
                    ON CONFLICT(owner,code) DO UPDATE SET {updates},updated_at=now()""",
                values,
            )


def _source_entry(info: Mapping, today: date) -> tuple[date, bool, str]:
    explicit = parse_date(info.get("entry_date"))
    if explicit is not None:
        return explicit, True, "position_entry_date"
    # Existing imported holdings lack a trustworthy purchase date. Starting
    # today is safe for peak tracking; max-hold is disabled for this state.
    return today, False, "monitor_bootstrap"


def monitor_position(
    *, code: str, info: Mapping, current_price: float, now: datetime, pro,
) -> dict | None:
    """Synchronize one position and return one deduplicated exit alert."""
    if current_price is None or float(current_price) <= 0:
        return None
    cost = float(info.get("cost") or 0)
    quantity = int(info.get("quantity") or 0)
    if cost <= 0 or quantity <= 0:
        return None
    owner = str(info.get("owner") or "default")
    code = bare_code(code)
    today = now.date()
    state = _load_state(owner, code)
    source_entry, reliable, source = _source_entry(info, today)
    reset = state is None or quantity > int(state.get("quantity") or 0)
    if state is not None and reliable:
        reset = reset or parse_date(state.get("entry_date")) != source_entry
    if reset:
        profile, profile_as_of, peak = _market_context(
            pro, code, source_entry, today, float(current_price)
        )
        state = {
            "owner": owner,
            "code": code,
            "entry_date": source_entry,
            "entry_date_reliable": reliable,
            "entry_price": cost,
            "quantity": quantity,
            **profile,
            "peak_price": max(peak, cost),
            "profile_as_of": profile_as_of,
            "source": source,
            "hard_stop_alert_date": None,
            "trail_alert_peak": None,
            "max_hold_alert_date": None,
        }
    else:
        state["quantity"] = quantity

    held_sessions = _trading_sessions_elapsed(
        pro, parse_date(state["entry_date"]) or today, today
    )
    decision = evaluate_exit(state, float(current_price), held_sessions, now)
    state["peak_price"] = decision["peak_price"]
    reason = decision["reason"]
    alert = None
    if reason == "adaptive_hard_stop":
        if parse_date(state.get("hard_stop_alert_date")) != today:
            state["hard_stop_alert_date"] = today
            alert = decision
    else:
        state["hard_stop_alert_date"] = None
    if reason == "adaptive_trailing_profit":
        last_peak = float(state.get("trail_alert_peak") or 0)
        if decision["peak_price"] > last_peak * 1.005:
            state["trail_alert_peak"] = decision["peak_price"]
            alert = decision
    if reason == "max_hold_10_sessions":
        if parse_date(state.get("max_hold_alert_date")) != today:
            state["max_hold_alert_date"] = today
            alert = decision
    _save_state(state)
    if alert is None:
        return None
    return {
        **alert,
        "band": state["band"],
        "atr_pct": float(state["atr_pct"]),
        "arm_pct": float(state["arm_pct"]),
        "trail_pct": float(state["trail_pct"]),
        "hard_stop_pct": float(state["hard_stop_pct"]),
        "entry_price": float(state["entry_price"]),
        "entry_date": parse_date(state["entry_date"]),
        "entry_date_reliable": bool(state["entry_date_reliable"]),
        "sellable": not (
            info.get("available_quantity") == 0
            and info.get("availability_as_of") == today.isoformat()
        ),
    }
