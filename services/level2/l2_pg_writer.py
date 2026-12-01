# -*- coding: utf-8 -*-
"""Reliable asynchronous PostgreSQL primary writer for L2 events."""
import queue
import threading
import time
import atexit
import logging

logger = logging.getLogger("l2.mqtt.pg_writer")


def _strip(code):
    return str(code).split('.')[0] if code else code


def _to_int(v):
    try:
        if v is None or v == '':
            return None
        return int(v)
    except (ValueError, TypeError):
        return None


_TRANS_SQL = ("INSERT INTO l2_trans "
              "(code,trade_date,trade_time,trade_price,trade_volume,trade_amount,"
              "bs_flag,exec_type,buy_no,sell_no,sub_seq,event_index,channel,market,"
              "function_code,source) VALUES %s")
_ORDER_SQL = ("INSERT INTO l2_order "
              "(code,trade_date,order_time,order_price,order_volume,order_type,"
              "bs_flag,channel,seq_no,order_no,market,function_code,source) VALUES %s")
_SNAPSHOT_SQL = ("INSERT INTO l2_snapshot "
                 "(code,trade_date,snapshot_time,pre_close,open_price,high_price,"
                 "low_price,last_price,volume,turnover,num_trades,ask_price,ask_vol,"
                 "bid_price,bid_vol,ask_num_orders,bid_num_orders,total_ask_vol,"
                 "total_bid_vol,avg_ask_price,avg_bid_price,limit_up,limit_down,iopv,"
                 "pre_close_iopv,trading_phase,is_after_hours,market,source) VALUES %s")


class L2PGStorageWorker:
    """Reliable PG/Timescale primary writer for the MQTT service.

    Unlike the transitional mirror below, a failed batch is never discarded.
    It remains in memory and is retried with bounded exponential backoff while
    the MQTT callback continues placing events into the bounded queue.
    """

    def __init__(
        self,
        dsn=None,
        *,
        queue_size=500_000,
        batch_size=2000,
        flush_interval=0.5,
    ):
        if dsn is None:
            from core.local_secrets import get_l2_pg_dsn

            dsn = get_l2_pg_dsn(required=True)
        self.dsn = dsn
        self.queue = queue.Queue(maxsize=queue_size)
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.stop_event = threading.Event()
        self._stats_lock = threading.Lock()
        self._stats = {
            "enqueued": 0,
            "written": 0,
            "dropped": 0,
            "write_errors": 0,
            "last_write_at": None,
            "last_error": None,
            "backend": "postgresql",
        }
        self.thread = threading.Thread(
            target=self._run, name="l2-pg-primary-writer", daemon=True
        )
        self.thread.start()
        atexit.register(self.stop)

    def enqueue(self, kind, code, data):
        try:
            self.queue.put_nowait((kind, code, data))
            with self._stats_lock:
                self._stats["enqueued"] += 1
            return True
        except queue.Full:
            with self._stats_lock:
                self._stats["dropped"] += 1
                self._stats["last_error"] = "PostgreSQL writer queue full"
            logger.critical("PG writer queue full; dropping %s/%s", kind, code)
            return False

    def stats(self):
        with self._stats_lock:
            return dict(self._stats, qsize=self.queue.qsize())

    @staticmethod
    def _event_values(kind, code, data):
        if kind == "l2":
            return kind, (
                _strip(code), data.get("trade_date"), data.get("snapshot_time"),
                data.get("pre_close"), data.get("open"), data.get("high"),
                data.get("low"), data.get("last"), _to_int(data.get("volume")),
                _to_int(data.get("turnover")), _to_int(data.get("num_trades")),
                data.get("ask_price"), data.get("ask_vol"), data.get("bid_price"),
                data.get("bid_vol"), data.get("ask_num_orders"),
                data.get("bid_num_orders"), _to_int(data.get("total_ask_vol")),
                _to_int(data.get("total_bid_vol")), data.get("avg_ask_price"),
                data.get("avg_bid_price"), data.get("limit_up"),
                data.get("limit_down"), data.get("iopv"),
                data.get("pre_close_iopv"), data.get("trading_phase"),
                _to_int(data.get("is_after_hours")), _to_int(data.get("market")),
                data.get("source") or "nats",
            )
        if kind == "trans":
            return kind, (
                _strip(code),
                data.get("trade_date"),
                data.get("trade_time"),
                data.get("price"),
                data.get("volume"),
                data.get("amount"),
                data.get("bs"),
                data.get("exec_type"),
                _to_int(data.get("buy_no")),
                _to_int(data.get("sell_no")),
                _to_int(data.get("subseq") or data.get("sub_seq")),
                _to_int(data.get("event_index")),
                _to_int(data.get("channel")),
                _to_int(data.get("market")),
                data.get("function_code"),
                data.get("source") or "mqtt",
            )
        return kind, (
            _strip(code),
            data.get("trade_date"),
            data.get("order_time"),
            data.get("price"),
            data.get("volume"),
            data.get("order_type"),
            data.get("bs"),
            _to_int(data.get("channel")),
            _to_int(data.get("seq_no")),
            _to_int(data.get("order_no")),
            _to_int(data.get("market")),
            data.get("function_code"),
            data.get("source") or "mqtt",
        )

    def _flush_with_retry(self, conn, snapshot_buf, trans_buf, order_buf):
        from datetime import datetime
        import psycopg2
        from psycopg2.extras import execute_values

        delay = 0.25
        while True:
            try:
                if conn is None or conn.closed:
                    conn = psycopg2.connect(self.dsn, connect_timeout=10)
                    conn.autocommit = False
                cur = conn.cursor()
                if snapshot_buf:
                    execute_values(cur, _SNAPSHOT_SQL, snapshot_buf, page_size=1000)
                if trans_buf:
                    execute_values(cur, _TRANS_SQL, trans_buf, page_size=1000)
                if order_buf:
                    execute_values(cur, _ORDER_SQL, order_buf, page_size=1000)
                conn.commit()
                count = len(snapshot_buf) + len(trans_buf) + len(order_buf)
                with self._stats_lock:
                    self._stats["written"] += count
                    self._stats["last_write_at"] = datetime.now().isoformat(
                        timespec="seconds"
                    )
                    self._stats["last_error"] = None
                return conn, True
            except Exception as exc:
                with self._stats_lock:
                    self._stats["write_errors"] += 1
                    self._stats["last_error"] = str(exc)
                logger.exception(
                    "PG primary batch failed; retaining and retrying %s rows in %.2fs",
                    len(snapshot_buf) + len(trans_buf) + len(order_buf),
                    delay,
                )
                try:
                    if conn:
                        conn.rollback()
                        conn.close()
                except Exception:
                    pass
                conn = None
                if self.stop_event.wait(delay):
                    # One final retry on shutdown; never silently report success.
                    try:
                        conn = psycopg2.connect(self.dsn, connect_timeout=5)
                        conn.autocommit = False
                        cur = conn.cursor()
                        if snapshot_buf:
                            execute_values(cur, _SNAPSHOT_SQL, snapshot_buf, page_size=1000)
                        if trans_buf:
                            execute_values(cur, _TRANS_SQL, trans_buf, page_size=1000)
                        if order_buf:
                            execute_values(cur, _ORDER_SQL, order_buf, page_size=1000)
                        conn.commit()
                        with self._stats_lock:
                            self._stats["written"] += (
                                len(snapshot_buf) + len(trans_buf) + len(order_buf)
                            )
                        return conn, True
                    except Exception:
                        logger.exception("final PG flush failed during shutdown")
                        return conn, False
                delay = min(delay * 2, 10.0)

    def _run(self):
        conn = None
        snapshot_buf = []
        trans_buf = []
        order_buf = []
        deadline = time.monotonic() + self.flush_interval
        while not self.stop_event.is_set() or not self.queue.empty():
            timeout = max(0.0, deadline - time.monotonic())
            try:
                event = self.queue.get(timeout=timeout)
                kind, values = self._event_values(*event)
                {"l2": snapshot_buf, "trans": trans_buf, "order": order_buf}[kind].append(values)
            except queue.Empty:
                pass
            if (len(snapshot_buf) + len(trans_buf) + len(order_buf)) >= self.batch_size or (
                (snapshot_buf or trans_buf or order_buf) and time.monotonic() >= deadline
            ):
                conn, ok = self._flush_with_retry(conn, snapshot_buf, trans_buf, order_buf)
                if ok:
                    snapshot_buf = []
                    trans_buf = []
                    order_buf = []
                deadline = time.monotonic() + self.flush_interval

        if snapshot_buf or trans_buf or order_buf:
            self._flush_with_retry(conn, snapshot_buf, trans_buf, order_buf)
        try:
            if conn:
                conn.close()
        except Exception:
            pass

    def stop(self, timeout=15.0):
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        if threading.current_thread() is not self.thread:
            self.thread.join(timeout=timeout)
