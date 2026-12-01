# -*- coding: utf-8 -*-
"""Single, throttled Tushare adapter used by production data pipelines.

Market data is never cached. Only complete, provider-verified trading calendar
rows may bridge a transient outage, with an explicit 72-hour expiry/provenance.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from typing import Any

import pandas as pd
import requests
import tushare

from core.config import get_tushare_token


LOGGER = logging.getLogger(__name__)
_CALL_INTERVAL_SECONDS = 0.32
_MAX_RETRIES = 2
_REQUEST_TIMEOUT_SECONDS = 30
_REQUEST_LOCK = threading.RLock()
_LAST_CALL_MONOTONIC = 0.0
_CALENDAR_LOCK = threading.RLock()
_CALENDAR_TTL_SECONDS = 72 * 3600
_CALENDAR_DIR = Path(__file__).resolve().parents[1] / "data" / "tushare_calendar"
_CALENDAR_SOURCE = "tushare:api.waditu.com:trade_cal"
_CALENDAR_FIELDS = ("exchange", "cal_date", "is_open", "pretrade_date")


def _configure_no_proxy() -> None:
    """Bypass local HTTP proxies only for Tushare, never for all hosts."""
    hosts = ("api.tushare.pro", "api.waditu.com")
    for key in ("NO_PROXY", "no_proxy"):
        current = os.environ.get(key, "").strip()
        if current == "*":
            # Preserve an explicit machine-wide choice made outside this
            # module; do not silently broaden or narrow it.
            continue
        values = [item.strip() for item in current.split(",") if item.strip()]
        for host in hosts:
            if host not in values:
                values.append(host)
        os.environ[key] = ",".join(values)


def _transient_failure(exc: Exception) -> bool:
    """Do not repeatedly retry authentication, permission or argument errors."""
    if isinstance(exc, (requests.ConnectionError, requests.Timeout,
                        requests.exceptions.ChunkedEncodingError,
                        ConnectionError, TimeoutError, socket.gaierror)):
        return True
    if isinstance(exc, requests.HTTPError):
        return exc.response is not None and exc.response.status_code in (408, 429, 500, 502, 503, 504)
    # Tushare raises a plain Exception for its own API rate-limit responses.
    message = str(exc).lower()
    return any(text in message for text in (
        "每分钟最多访问", "每秒最多访问", "rate limit", "too many requests",
    ))


def _calendar_digest(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _calendar_rows(frame, exchange: str, start: str, end: str) -> list[dict]:
    """Require every calendar day explicitly; missing rows never mean holiday."""
    if not isinstance(frame, pd.DataFrame) or not set(_CALENDAR_FIELDS).issubset(frame.columns):
        raise ValueError("trade_cal missing required provider fields")
    values = frame.loc[:, list(_CALENDAR_FIELDS)].copy()
    expected = set(pd.date_range(start, end).strftime("%Y%m%d"))
    if len(values) != len(expected) or set(values.cal_date.astype(str)) != expected:
        raise ValueError("trade_cal incomplete or duplicate calendar coverage")
    if not values.exchange.eq(exchange).all() or not values.is_open.isin([0, 1]).all():
        raise ValueError("trade_cal invalid exchange or open/closed flags")
    for value in values.pretrade_date:
        datetime.strptime(str(value), "%Y%m%d")
    values["cal_date"] = values.cal_date.astype(str)
    values["pretrade_date"] = values.pretrade_date.astype(str)
    values["is_open"] = values.is_open.astype(int)
    return values.to_dict(orient="records")


def _read_calendar_store(exchange: str) -> dict:
    path = _CALENDAR_DIR / f"{exchange}.json"
    try:
        if path.stat().st_size > 4_000_000:
            return {}
        document = json.loads(path.read_text(encoding="utf-8"))
        digest = document.pop("sha256", None)
        if (document.get("schema") != 1 or document.get("source") != _CALENDAR_SOURCE
                or document.get("exchange") != exchange
                or digest != _calendar_digest(document)):
            return {}
        days = document.get("days", {})
        return days if isinstance(days, dict) else {}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _save_calendar(rows: list[dict], exchange: str, fetched_at: float) -> None:
    """Atomic local cache; a failed cache write never discards a live response."""
    temp_name = None
    try:
        with _CALENDAR_LOCK:
            days = _read_calendar_store(exchange)
            days = {day: item for day, item in days.items()
                    if isinstance(item, dict) and isinstance(item.get("fetched_at"), (int, float))
                    and 0 <= fetched_at - item["fetched_at"] <= _CALENDAR_TTL_SECONDS}
            for row in rows:
                days[row["cal_date"]] = {"row": row, "fetched_at": fetched_at}
            payload = {"schema": 1, "source": _CALENDAR_SOURCE,
                       "exchange": exchange, "days": days}
            payload["sha256"] = _calendar_digest(payload)
            _CALENDAR_DIR.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=_CALENDAR_DIR,
                                             prefix=f"{exchange}.", suffix=".tmp", delete=False) as handle:
                temp_name = handle.name
                json.dump(payload, handle, ensure_ascii=True)
            os.replace(temp_name, _CALENDAR_DIR / f"{exchange}.json")
    except (OSError, ValueError, TypeError, AttributeError):
        LOGGER.warning("Tushare trade_cal verified cache could not be saved")
    finally:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def _cached_calendar(exchange: str, start: str, end: str):
    with _CALENDAR_LOCK:
        days = _read_calendar_store(exchange)
    now = time.time()
    entries = [days.get(day) for day in pd.date_range(start, end).strftime("%Y%m%d")]
    if not entries or any(not isinstance(item, dict) for item in entries):
        return None
    try:
        times = [float(item["fetched_at"]) for item in entries]
        if any(not (0 <= now - fetched <= _CALENDAR_TTL_SECONDS) for fetched in times):
            return None
        frame = pd.DataFrame([item["row"] for item in entries])
        _calendar_rows(frame, exchange, start, end)
    except (KeyError, TypeError, ValueError):
        return None
    frame = frame.sort_values("cal_date", ascending=False).reset_index(drop=True)
    frame.attrs.update(source=_CALENDAR_SOURCE, transport="verified_calendar_cache",
                       oldest_fetched_at=datetime.fromtimestamp(min(times), timezone.utc).isoformat(),
                       cache_age_seconds=round(now - min(times), 3),
                       cache_ttl_seconds=_CALENDAR_TTL_SECONDS, coverage_complete=True)
    return frame


class ProxyPro:
    """Compatibility facade over one Tushare Pro client."""

    def __init__(self):
        _configure_no_proxy()
        token = get_tushare_token()
        if not token:
            raise RuntimeError(
                "TUSHARE_TOKEN is not configured in environment/config"
            )
        self._pro = tushare.pro_api(token, timeout=_REQUEST_TIMEOUT_SECONDS)

    def _request(self, api_name: str, **params):
        global _LAST_CALL_MONOTONIC
        last_error: Exception | None = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                with _REQUEST_LOCK:
                    delay = (
                        _CALL_INTERVAL_SECONDS
                        - (time.monotonic() - _LAST_CALL_MONOTONIC)
                    )
                    if delay > 0:
                        time.sleep(delay)
                    method = getattr(self._pro, api_name)
                    try:
                        result = method(**params)
                    finally:
                        _LAST_CALL_MONOTONIC = time.monotonic()
                return pd.DataFrame() if result is None else result
            except Exception as exc:
                last_error = exc
                if attempt >= _MAX_RETRIES or not _transient_failure(exc):
                    break
                wait = float(attempt + 1)
                LOGGER.warning(
                    "Tushare %s attempt %s failed; retrying in %.1fs (%s)",
                    api_name,
                    attempt + 1,
                    wait,
                    type(exc).__name__,
                )
                time.sleep(wait)
        raise RuntimeError(
            f"Tushare {api_name} failed after {attempt + 1} attempts ({type(last_error).__name__})"
        ) from last_error

    def _call(self, api_name: str, params: dict | None = None, fields: str = ""):
        """Compatibility for the former proxy's generic call interface."""
        values = dict(params or {})
        if fields:
            values["fields"] = fields
        return self.trade_cal(**values) if api_name == "trade_cal" else self._request(api_name, **values)

    def trade_cal(self, *args, **params):
        """Live-first calendar; bounded verified fallback only for transient errors.

        Other exchanges/pagination retain the native API interface without a
        cache. No calendar is inferred from weekdays or a hardcoded holiday list.
        """
        if args:
            with _REQUEST_LOCK:
                return self._pro.trade_cal(*args, **params)
        exchange = params.get("exchange") or "SSE"
        start, end = params.get("start_date"), params.get("end_date")
        fields = params.get("fields") or ""
        supported = {"exchange", "start_date", "end_date", "is_open", "fields"}
        columns = [part.strip() for part in fields.split(",") if part.strip()]
        if (exchange not in ("SSE", "SZSE") or set(params) - supported
                or not start or not end or set(columns) - set(_CALENDAR_FIELDS)
                or str(params.get("is_open", "")) not in ("", "0", "1")):
            return self._request("trade_cal", **params)
        try:
            first, last = (datetime.strptime(str(value), "%Y%m%d") for value in (start, end))
        except ValueError:
            return self._request("trade_cal", **params)
        if not 0 <= (last - first).days <= 3660:
            return self._request("trade_cal", **params)
        canonical = {"exchange": exchange, "start_date": str(start), "end_date": str(end),
                     "fields": ",".join(_CALENDAR_FIELDS)}
        try:
            frame = self._request("trade_cal", **canonical)
        except RuntimeError as exc:
            if not _transient_failure(exc.__cause__ or exc):
                raise
            frame = _cached_calendar(exchange, str(start), str(end))
            if frame is None:
                raise
            LOGGER.warning("Tushare trade_cal using verified cache exchange=%s range=%s:%s age=%.1fs ttl=%ss",
                           exchange, start, end, frame.attrs["cache_age_seconds"], _CALENDAR_TTL_SECONDS)
        else:
            rows = _calendar_rows(frame, exchange, str(start), str(end))
            fetched_at = time.time()
            _save_calendar(rows, exchange, fetched_at)
            frame.attrs.update(source=_CALENDAR_SOURCE, transport="live",
                               fetched_at=datetime.fromtimestamp(fetched_at, timezone.utc).isoformat(),
                               coverage_complete=True)
        if str(params.get("is_open", "")) in ("0", "1"):
            frame = frame.loc[frame.is_open == int(params["is_open"])].copy()
        if columns:
            frame = frame.loc[:, columns].copy()
        return frame

    def daily(self, ts_code=None, limit=60, **kw):
        """Return raw, unadjusted daily bars.

        ``limit`` is translated only for legacy per-stock calls without a
        date filter; no qfq/hfq adjustment is applied.
        """
        params = dict(kw)
        if ts_code:
            params["ts_code"] = ts_code
        has_date_filter = any(
            params.get(key) for key in ("trade_date", "start_date", "end_date")
        )
        if ts_code and not has_date_filter:
            params["end_date"] = datetime.now().strftime("%Y%m%d")
            params["start_date"] = (
                datetime.now() - timedelta(days=max(int(limit), 1) * 2 + 15)
            ).strftime("%Y%m%d")
        frame = self._request("daily", **params)
        if ts_code and not frame.empty and limit:
            frame = (
                frame.sort_values("trade_date", ascending=False)
                .head(int(limit))
                .copy()
            )
        return frame

    def moneyflow(self, **kw):
        return self._request("moneyflow", **kw)

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._pro, name)
        if not callable(attribute):
            return attribute

        def call(*args, **kwargs):
            # Production callers use keyword arguments.  Positional calls are
            # retained for compatibility with third-party Tushare methods.
            if args:
                with _REQUEST_LOCK:
                    return attribute(*args, **kwargs)
            return self._request(name, **kwargs)

        return call


_proxy_instance: ProxyPro | None = None
_PROXY_LOCK = threading.Lock()


def get_proxy() -> ProxyPro:
    global _proxy_instance
    if _proxy_instance is None:
        with _PROXY_LOCK:
            if _proxy_instance is None:
                _proxy_instance = ProxyPro()
    return _proxy_instance
