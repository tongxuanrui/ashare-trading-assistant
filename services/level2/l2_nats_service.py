#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Production NATS receiver for the 100-stock OpenClaw Level-2 pool.

The network callback performs only packed-binary decoding and a non-blocking
enqueue. PostgreSQL writes remain in the existing background batch writer so
all downstream v5.2 and flow consumers keep their current tables and queries.
"""
from __future__ import annotations

import asyncio
import ctypes
from datetime import date, datetime, time as clock_time
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import signal
import struct
import sys
import tempfile
import time
from typing import Callable, Optional


WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from nats.aio.client import Client as NATS

from core.mqtt_config import SubscriptionSnapshot, get_subscription_snapshot
from core.nats_config import NATSConfigError, get_nats_connection_params
from core.pool_priority import reconcile_protected_subscription_pool
from services.level2.l2_pg_writer import L2PGStorageWorker


LOG_DIR = WORKSPACE / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = LOG_DIR / "l2_nats_service.log"
PID_PATH = LOG_DIR / "l2_nats_service.pid"
HEALTH_PATH = LOG_DIR / "l2_nats_health.json"

_handler = RotatingFileHandler(
    LOG_PATH, maxBytes=10 * 1024 * 1024, backupCount=8, encoding="utf-8"
)
_handler.setFormatter(
    logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
)
logging.basicConfig(level=logging.INFO, handlers=[_handler], force=True)
logger = logging.getLogger("l2.nats.service")


SNAPSHOT_STRUCT = struct.Struct("<32sBii5I3q10I10q10I10q10i10i2q6I8si")
TRANS_STRUCT = struct.Struct("<32sBiiqIqqqqccci")
ORDER_STRUCT = struct.Struct("<32sBiiqqIqccci")
EXPECTED_SIZES = {"l2": 457, "trans": 92, "order": 76}
assert SNAPSHOT_STRUCT.size == EXPECTED_SIZES["l2"]
assert TRANS_STRUCT.size == EXPECTED_SIZES["trans"]
assert ORDER_STRUCT.size == EXPECTED_SIZES["order"]

SUBJECT_RE = re.compile(r"^stk\.(l2|trans|order)\.(\d{6})$")
SUBSCRIPTION_POLL_SECONDS = 5.0
LOCKED_POOL_POLL_SECONDS = 10 * 60.0
HEALTH_POLL_SECONDS = 15.0
NO_DATA_RECONNECT_SECONDS = 180.0


class AlreadyRunning(RuntimeError):
    pass


class SingleInstance:
    def __init__(self, name: str = "OpenClawL2NATSPrimary"):
        self.name = name
        self.handle = None
        self.fd = None
        self.path: Optional[Path] = None

    def acquire(self) -> None:
        if os.name == "nt":
            self.handle = ctypes.windll.kernel32.CreateMutexW(None, False, self.name)
            if not self.handle:
                raise OSError("CreateMutexW failed")
            if ctypes.windll.kernel32.GetLastError() == 183:
                ctypes.windll.kernel32.CloseHandle(self.handle)
                self.handle = None
                raise AlreadyRunning("Level-2 NATS service is already running")
            return
        self.path = LOG_DIR / "l2_nats_service.lock"
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, str(os.getpid()).encode("ascii"))
        except FileExistsError as exc:
            raise AlreadyRunning("Level-2 NATS service is already running") from exc

    def release(self) -> None:
        if self.handle:
            ctypes.windll.kernel32.CloseHandle(self.handle)
            self.handle = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.path:
            self.path.unlink(missing_ok=True)


def _atomic_json_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temporary, path, payload)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _replace_with_retry(temporary: str, path: Path, payload: dict) -> None:
    """Windows readers can hold the target briefly; retry then fall back to in-place write."""
    last_error: Optional[BaseException] = None
    for _ in range(12):
        try:
            os.replace(temporary, path)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(0.05)
    logger.warning("atomic replace failed after retries (%s); falling back to in-place write", last_error)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def _text(value: bytes) -> str:
    return value.decode("ascii", "replace").rstrip("\x00").strip()


def _character(value: bytes) -> str:
    return value.decode("ascii", "replace").replace("\x00", "").strip()


def _date_text(value: int) -> str:
    raw = f"{int(value):08d}"
    return datetime.strptime(raw, "%Y%m%d").date().isoformat()


def _time_text(value: int) -> str:
    return f"{int(value):09d}"


def decode_message(subject: str, payload: bytes) -> tuple[str, str, dict]:
    match = SUBJECT_RE.fullmatch(subject)
    if not match:
        raise ValueError(f"unsupported NATS subject: {subject}")
    kind, topic_code = match.groups()
    expected = EXPECTED_SIZES[kind]
    if len(payload) != expected:
        raise ValueError(
            f"NATS {kind} payload size mismatch: expected={expected} actual={len(payload)}"
        )

    if kind == "l2":
        values = SNAPSHOT_STRUCT.unpack(payload)
        payload_code = _text(values[0])
        market, raw_date, raw_time = values[1:4]
        offset = 4
        pre_close, open_price, high, low, last = values[offset:offset + 5]
        offset += 5
        volume, turnover, num_trades = values[offset:offset + 3]
        offset += 3
        ask_price = values[offset:offset + 10]
        offset += 10
        ask_vol = values[offset:offset + 10]
        offset += 10
        bid_price = values[offset:offset + 10]
        offset += 10
        bid_vol = values[offset:offset + 10]
        offset += 10
        ask_num_orders = values[offset:offset + 10]
        offset += 10
        bid_num_orders = values[offset:offset + 10]
        offset += 10
        total_ask_vol, total_bid_vol = values[offset:offset + 2]
        offset += 2
        avg_ask_price, avg_bid_price, limit_up, limit_down, iopv, pre_close_iopv = (
            values[offset:offset + 6]
        )
        offset += 6
        trading_phase, is_after_hours = values[offset:offset + 2]
        data = {
            "trade_date": _date_text(raw_date),
            "snapshot_time": _time_text(raw_time),
            "pre_close": pre_close / 10000.0,
            "open": open_price / 10000.0,
            "high": high / 10000.0,
            "low": low / 10000.0,
            "last": last / 10000.0,
            "volume": volume,
            "turnover": turnover,
            "num_trades": num_trades,
            "ask_price": [value / 10000.0 for value in ask_price],
            "ask_vol": list(ask_vol),
            "bid_price": [value / 10000.0 for value in bid_price],
            "bid_vol": list(bid_vol),
            "ask_num_orders": list(ask_num_orders),
            "bid_num_orders": list(bid_num_orders),
            "total_ask_vol": total_ask_vol,
            "total_bid_vol": total_bid_vol,
            "avg_ask_price": avg_ask_price / 10000.0,
            "avg_bid_price": avg_bid_price / 10000.0,
            "limit_up": limit_up / 10000.0,
            "limit_down": limit_down / 10000.0,
            "iopv": iopv / 10000.0,
            "pre_close_iopv": pre_close_iopv / 10000.0,
            "trading_phase": _text(trading_phase),
            "is_after_hours": is_after_hours,
            "market": market,
            "source": "nats",
        }
        if payload_code and payload_code != topic_code:
            raise ValueError(
                f"NATS subject/payload symbol mismatch: {topic_code} != {payload_code}"
            )
        return kind, topic_code, data
    elif kind == "trans":
        (
            raw_symbol, market, trade_date, trade_time, event_index, raw_price,
            volume, turnover, buy_id, sell_id, bs_flag, order_kind,
            function_code, channel,
        ) = TRANS_STRUCT.unpack(payload)
        symbol = _text(raw_symbol)
        if symbol and symbol != topic_code:
            raise ValueError(
                f"NATS subject/payload symbol mismatch: {topic_code} != {symbol}"
            )
        return kind, topic_code, {
            "code": symbol or topic_code,
            "trade_date": _date_text(trade_date),
            "trade_time": _time_text(trade_time),
            "event_index": event_index,
            "price": raw_price / 10000.0,
            "volume": volume,
            "amount": turnover,
            "buy_no": buy_id,
            "sell_no": sell_id,
            "bs": _character(bs_flag),
            "exec_type": _character(order_kind),
            "function_code": _character(function_code),
            "channel": channel,
            "market": market,
            "source": "nats",
        }

    (
        raw_symbol, market, trade_date, order_time, event_index, order_no,
        raw_price, volume, bs_flag, order_kind, function_code, channel,
    ) = ORDER_STRUCT.unpack(payload)
    symbol = _text(raw_symbol)
    if symbol and symbol != topic_code:
        raise ValueError(
            f"NATS subject/payload symbol mismatch: {topic_code} != {symbol}"
        )
    return kind, topic_code, {
        "code": symbol or topic_code,
        "trade_date": _date_text(trade_date),
        "order_time": _time_text(order_time),
        "seq_no": event_index,
        "order_no": order_no,
        "price": raw_price / 10000.0,
        "volume": volume,
        "bs": _character(bs_flag),
        "order_type": _character(order_kind),
        "function_code": _character(function_code),
        "channel": channel,
        "market": market,
        "source": "nats",
    }


def is_data_flow_expected(now: Optional[datetime] = None) -> bool:
    now = now or datetime.now()
    try:
        from core.trading_calendar import is_trade_day

        if not is_trade_day(now.date()):
            return False
    except Exception:
        if now.weekday() >= 5:
            return False
    current = now.time()
    return (
        clock_time(9, 30) <= current <= clock_time(11, 30)
        or clock_time(13, 0) <= current <= clock_time(15, 0)
    )


class L2NATSService:
    def __init__(
        self,
        *,
        storage_worker=None,
        settings: Optional[dict] = None,
        pool_loader: Callable[[], SubscriptionSnapshot] = get_subscription_snapshot,
        client=None,
    ):
        self.settings = settings or get_nats_connection_params()
        self.writer = storage_worker or L2PGStorageWorker()
        self.pool_loader = pool_loader
        self.nc = client or NATS()
        self.current_snapshot: Optional[SubscriptionSnapshot] = None
        self.subscriptions: dict[str, object] = {}
        self.stop_event = asyncio.Event()
        self.connected = False
        self.connected_at: Optional[datetime] = None
        self.last_message_at: Optional[datetime] = None
        self.message_count = 0
        self.parse_errors = 0
        self.connection_errors = 0
        self.reconnect_count = 0
        self.seen_date = date.today()
        self.seen_l2: set[str] = set()
        self.seen_trans: set[str] = set()
        self.seen_order: set[str] = set()

    async def _error_cb(self, exc) -> None:
        self.connection_errors += 1
        logger.error("NATS asynchronous error: %s", exc)

    async def _disconnected_cb(self) -> None:
        self.connected = False
        logger.warning("NATS disconnected; automatic reconnect enabled")

    async def _reconnected_cb(self) -> None:
        self.connected = True
        self.connected_at = datetime.now()
        self.reconnect_count += 1
        logger.info("NATS reconnected server=%s", getattr(self.nc, "connected_url", None))

    async def _closed_cb(self) -> None:
        self.connected = False
        logger.warning("NATS connection closed")

    async def connect(self) -> None:
        await self.nc.connect(
            servers=self.settings["servers"],
            user=self.settings["username"],
            password=self.settings["password"],
            name=self.settings["name"],
            allow_reconnect=True,
            max_reconnect_attempts=-1,
            reconnect_time_wait=self.settings["reconnect_time_wait"],
            connect_timeout=self.settings["connect_timeout"],
            ping_interval=self.settings["ping_interval"],
            max_outstanding_pings=self.settings["max_outstanding_pings"],
            error_cb=self._error_cb,
            disconnected_cb=self._disconnected_cb,
            reconnected_cb=self._reconnected_cb,
            closed_cb=self._closed_cb,
        )
        self.connected = bool(self.nc.is_connected)
        self.connected_at = datetime.now() if self.connected else None
        logger.info(
            "NATS connected server=%s client=%s",
            getattr(self.nc, "connected_url", None), self.settings["name"],
        )

    def _reset_daily_counters(self) -> None:
        if self.seen_date == date.today():
            return
        self.seen_date = date.today()
        self.seen_l2.clear()
        self.seen_trans.clear()
        self.seen_order.clear()
        self.message_count = 0

    async def _on_message(self, msg) -> None:
        try:
            kind, code, data = decode_message(msg.subject, msg.data)
            if not self.writer.enqueue(kind, code, data):
                return
            self._reset_daily_counters()
            self.message_count += 1
            self.last_message_at = datetime.now()
            {
                "l2": self.seen_l2,
                "trans": self.seen_trans,
                "order": self.seen_order,
            }[kind].add(code)
            if self.message_count <= 3 or self.message_count % 10000 == 0:
                logger.info("received message=%s subject=%s", self.message_count, msg.subject)
        except Exception as exc:
            self.parse_errors += 1
            if self.parse_errors <= 10 or self.parse_errors % 100 == 0:
                logger.exception("NATS message parse/enqueue failed: %s", exc)

    def desired_subjects(self, stocks) -> list[str]:
        return [
            f"stk.{kind}.{code}"
            for code in stocks
            for kind in self.settings["subscription_kinds"]
        ]

    def limited_snapshot(self, snapshot: SubscriptionSnapshot) -> SubscriptionSnapshot:
        kinds = len(self.settings["subscription_kinds"])
        stock_limit = self.settings["max_subjects"] // kinds
        stocks = snapshot.stocks[:stock_limit]
        return SubscriptionSnapshot(
            stocks=stocks,
            revision=f"{snapshot.revision}:nats-top-{stock_limit}",
            source=f"{snapshot.source}.priority_prefix",
            updated_at=snapshot.updated_at,
        )

    async def sync_subscriptions(self) -> bool:
        snapshot = self.limited_snapshot(await asyncio.to_thread(self.pool_loader))
        desired = set(self.desired_subjects(snapshot.stocks))
        current = set(self.subscriptions)
        removed = sorted(current - desired)
        added = [subject for subject in self.desired_subjects(snapshot.stocks) if subject not in current]
        for subject in removed:
            subscription = self.subscriptions.pop(subject)
            await subscription.unsubscribe()
        for subject in added:
            self.subscriptions[subject] = await self.nc.subscribe(
                subject,
                cb=self._on_message,
                pending_msgs_limit=1_000_000,
                pending_bytes_limit=256 * 1024 * 1024,
            )
        changed = bool(removed or added)
        self.current_snapshot = snapshot
        if changed:
            logger.info(
                "NATS subscriptions reconciled stocks=%s subjects=%s added=%s removed=%s revision=%s",
                len(snapshot.stocks), len(self.subscriptions), len(added), len(removed),
                snapshot.revision,
            )
        return changed

    def _health_payload(self) -> dict:
        self._reset_daily_counters()
        now = datetime.now()
        desired_stocks = set(self.current_snapshot.stocks if self.current_snapshot else ())
        expected_subjects = len(desired_stocks) * len(self.settings["subscription_kinds"])
        connected = bool(getattr(self.nc, "is_connected", self.connected))
        if not connected:
            status = "DOWN" if is_data_flow_expected(now) else "IDLE"
            reason = "NATS disconnected; reconnect loop active"
        elif len(self.subscriptions) != expected_subjects:
            status = "DEGRADED"
            reason = f"NATS subscriptions incomplete {len(self.subscriptions)}/{expected_subjects}"
        elif is_data_flow_expected(now) and (
            self.last_message_at is None
            or (now - self.last_message_at).total_seconds() > NO_DATA_RECONNECT_SECONDS
        ):
            status = "DOWN"
            reason = "NATS connected but realtime Level-2 data is stale"
        elif is_data_flow_expected(now):
            status = "HEALTHY"
            reason = "NATS + subscriptions + PostgreSQL healthy"
        else:
            status = "IDLE"
            reason = "NATS connected and subscribed; market data not expected"
        return {
            "schema_version": 3,
            "transport": "nats",
            "status": status,
            "reason": reason,
            "updated_at": now.isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "connected": connected,
            "connected_at": self.connected_at.isoformat(timespec="seconds") if self.connected_at else None,
            "last_message_at": self.last_message_at.isoformat(timespec="seconds") if self.last_message_at else None,
            "message_count": self.message_count,
            "parse_errors": self.parse_errors,
            "connection_errors": self.connection_errors,
            "reconnect_count": self.reconnect_count,
            "pool_revision": self.current_snapshot.revision if self.current_snapshot else None,
            "pool_source": self.current_snapshot.source if self.current_snapshot else None,
            "desired_stock_count": len(desired_stocks),
            "subscribed_stock_count": len(desired_stocks) if len(self.subscriptions) == expected_subjects else 0,
            "expected_topic_count": expected_subjects,
            "subscribed_subject_count": len(self.subscriptions),
            "subscription_kinds": list(self.settings["subscription_kinds"]),
            "max_subjects": self.settings["max_subjects"],
            "snapshot_stock_coverage": len(self.seen_l2 & desired_stocks),
            "trans_stock_coverage": len(self.seen_trans & desired_stocks),
            "order_stock_coverage": len(self.seen_order & desired_stocks),
            "any_l2_stock_coverage": len((self.seen_trans | self.seen_order) & desired_stocks),
            "flow_expected_now": is_data_flow_expected(now),
            "config_error": None,
            "pg_writer": self.writer.stats(),
        }

    def write_health(self) -> dict:
        payload = self._health_payload()
        _atomic_json_write(HEALTH_PATH, payload)
        return payload

    async def controller(self) -> None:
        last_pool_check = 0.0
        last_health = 0.0
        while not self.stop_event.is_set():
            loop_time = asyncio.get_running_loop().time()
            try:
                if loop_time - last_pool_check >= LOCKED_POOL_POLL_SECONDS:
                    await asyncio.to_thread(reconcile_protected_subscription_pool)
                    last_pool_check = loop_time
                await self.sync_subscriptions()
            except (NATSConfigError, RuntimeError, OSError) as exc:
                logger.exception("NATS subscription controller failed: %s", exc)
            if loop_time - last_health >= HEALTH_POLL_SECONDS:
                last_health = loop_time
                try:
                    self.write_health()
                except Exception as exc:  # health file is advisory; never kill the feed
                    logger.warning("health write failed: %s", exc)
            try:
                await asyncio.wait_for(self.stop_event.wait(), SUBSCRIPTION_POLL_SECONDS)
            except asyncio.TimeoutError:
                pass

    async def run(self) -> None:
        await asyncio.to_thread(reconcile_protected_subscription_pool)
        self.current_snapshot = self.limited_snapshot(
            await asyncio.to_thread(self.pool_loader)
        )
        await self.connect()
        await self.sync_subscriptions()
        self.write_health()
        logger.info(
            "production Level-2 NATS started stocks=%s subjects=%s kinds=%s",
            len(self.current_snapshot.stocks), len(self.subscriptions),
            ",".join(self.settings["subscription_kinds"]),
        )
        await self.controller()

    async def shutdown(self) -> None:
        self.stop_event.set()
        try:
            if not getattr(self.nc, "is_closed", True):
                await self.nc.drain()
        except Exception:
            logger.exception("NATS drain failed; closing connection")
            try:
                await self.nc.close()
            except Exception:
                pass
        await asyncio.to_thread(self.writer.stop)
        self.connected = False
        self.write_health()


async def async_main() -> int:
    instance = SingleInstance()
    instance.acquire()
    PID_PATH.write_text(str(os.getpid()), encoding="ascii")
    service: Optional[L2NATSService] = None
    loop = asyncio.get_running_loop()
    try:
        service = L2NATSService()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, service.stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass
        await service.run()
        return 0
    except AlreadyRunning as exc:
        logger.info("%s", exc)
        return 0
    except Exception as exc:
        logger.exception("fatal Level-2 NATS service error: %s", exc)
        return 1
    finally:
        if service is not None:
            await service.shutdown()
        PID_PATH.unlink(missing_ok=True)
        instance.release()


def main() -> int:
    return asyncio.run(async_main())


if __name__ == "__main__":
    raise SystemExit(main())
