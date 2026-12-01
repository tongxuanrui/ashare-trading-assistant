# -*- coding: utf-8 -*-
"""Daily and historical v5.2 snapshot producer.

The locked scoring file is executed unchanged under an isolated, read-only
data context.  Historical L2 comes from ClickHouse; current closing L2 comes
from PostgreSQL through ``build_snapshot``.  Only this wrapper writes the
complete per-code daily results to PostgreSQL.
"""
from __future__ import annotations

import argparse
import builtins
import contextlib
from dataclasses import replace
from datetime import date, datetime, time as dt_time, timedelta
import hashlib
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import types
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Iterable, Mapping, Sequence

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from core.channel_b_scanner import recent_trade_dates
from core.l2_pg import connection, fetchall_dict
from core.mqtt_config import get_subscription_snapshot
from core.realtime_quality_gate import QualityPolicy, evaluate_snapshot
from core.tushare_proxy import get_proxy
from core.v52_realtime_snapshot import (
    DB_PATH,
    RealtimeSnapshot,
    SnapshotProxy,
    SnapshotRTPro,
    Universe,
    _split_result,
    bare,
    build_snapshot,
    norm,
)
from services.v52_limit_up_history_adapter import (
    ADAPTER_VERSION as LIMIT_UP_ADAPTER_VERSION,
    LIMIT_UP_THRESHOLD,
    run_history_engine,
)


ENGINE = ROOT / "tmp_screening_v5.2.py"
ENGINE_SHA256 = "812d38d2bbfd8a32de7db5a465843d87f0db0457c168a98e862fb904a45ab4cd"
STATE_DIR = ROOT / "data" / "v52_daily"
ARCHIVE_DIR = STATE_DIR / "archive"
HEALTH_PATH = STATE_DIR / "health.json"
REALTIME_LATEST_PATH = ROOT / "data" / "v52_realtime" / "latest.json"
LOCK_PATH = STATE_DIR / "producer.lock"
PIPELINE_VERSION = "v5.2_daily_snapshot"
MIN_GLOBAL_COVERAGE = 0.96


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_locked_engine() -> str:
    actual = _sha256(ENGINE)
    if actual != ENGINE_SHA256:
        raise RuntimeError(
            f"v5.2 locked engine hash mismatch: {actual} != {ENGINE_SHA256}"
        )
    return actual


def atomic_json(path: Path, payload: Mapping) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextlib.contextmanager
def producer_lock():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            import psutil

            pid = int(LOCK_PATH.read_text(encoding="ascii").strip())
            if psutil.pid_exists(pid):
                raise RuntimeError(f"v5.2 daily producer already running pid={pid}")
        except (ValueError, OSError):
            pass
        LOCK_PATH.unlink(missing_ok=True)
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.write(fd, str(os.getpid()).encode("ascii"))
    try:
        yield
    finally:
        os.close(fd)
        LOCK_PATH.unlink(missing_ok=True)


def load_pool() -> tuple[Universe, dict[str, str]]:
    snapshot = get_subscription_snapshot()
    rows = fetchall_dict(
        """
        SELECT p.position,p.code,
               COALESCE(NULLIF(l.name,''),NULLIF(w.name,''),p.code) name
        FROM mqtt_subscription_pool p
        LEFT JOIN pool_locked_codes l ON l.code=p.code AND l.enabled
        LEFT JOIN watchlist w ON split_part(w.code,'.',1)=p.code AND w.is_active
        ORDER BY p.position
        """
    )
    by_code = {str(row["code"]): str(row["name"] or row["code"]) for row in rows}
    missing = {code for code, name in by_code.items() if name == code}
    if missing:
        master = get_proxy().stock_basic(
            exchange="",
            list_status="L",
            fields="ts_code,name",
        )
        if master is not None and not master.empty:
            for row in master.to_dict("records"):
                code = bare(row.get("ts_code"))
                name = str(row.get("name") or "").strip()
                if code in missing and name:
                    by_code[code] = name
    unresolved = sorted(code for code, name in by_code.items() if name == code)
    if unresolved:
        raise RuntimeError(f"股票名称不完整，拒绝生成板块评分: {unresolved}")
    stocks = tuple(
        (
            norm(code),
            by_code.get(code, code),
            "monitor",
        )
        for code in snapshot.stocks
    )
    return Universe(stocks=stocks, version=snapshot.revision), by_code


def load_locked_pool() -> tuple[Universe, dict[str, str]]:
    """Return only enabled fixed stocks for reproducible strategy replay."""
    rows = fetchall_dict(
        """SELECT code,name,priority FROM pool_locked_codes
           WHERE enabled ORDER BY priority,code"""
    )
    if not rows:
        raise RuntimeError("pool_locked_codes has no enabled stocks")
    names = {
        bare(row["code"]): str(row["name"] or bare(row["code"]))
        for row in rows
    }
    unresolved = sorted(code for code, name in names.items() if name == code)
    if unresolved:
        raise RuntimeError(f"locked stock names missing: {unresolved}")
    stocks = tuple(
        (norm(row["code"]), names[bare(row["code"])], "locked_replay")
        for row in rows
    )
    version = "locked:" + hashlib.sha256(
        ",".join(bare(row["code"]) for row in rows).encode("ascii")
    ).hexdigest()[:16]
    return Universe(stocks=stocks, version=version), names


def load_trend_reserve_pool() -> tuple[Universe, dict[str, str]]:
    """Return the active CH trend reserve without changing the locked engine."""
    rows = fetchall_dict(
        """SELECT code,name FROM watchlist
           WHERE is_active AND pool_type='ch_trend_reserve'
           ORDER BY code"""
    )
    if not rows:
        raise RuntimeError("active CH trend reserve is empty")
    names = {
        bare(row["code"]): str(row["name"] or bare(row["code"]))
        for row in rows
    }
    unresolved = sorted(code for code, name in names.items() if name == code)
    if unresolved:
        raise RuntimeError(f"trend reserve stock names missing: {unresolved}")
    stocks = tuple(
        (norm(row["code"]), names[bare(row["code"])], "trend_reserve_replay")
        for row in rows
    )
    version = "trend-reserve:" + hashlib.sha256(
        ",".join(sorted(names)).encode("ascii")
    ).hexdigest()[:16]
    return Universe(stocks=stocks, version=version), names


def _fetch_one_daily(code: str, end_date: str) -> tuple[str, pd.DataFrame]:
    start = (
        datetime.strptime(end_date, "%Y%m%d") - timedelta(days=180)
    ).strftime("%Y%m%d")
    frame = get_proxy().daily(
        ts_code=norm(code),
        start_date=start,
        end_date=end_date,
        limit=80,
    )
    if frame is None or frame.empty:
        return norm(code), pd.DataFrame()
    result = frame.copy()
    result["trade_date"] = result["trade_date"].astype(str)
    return norm(code), result.sort_values("trade_date").reset_index(drop=True)


def fetch_daily_master(
    codes: Sequence[str], end_date: str, workers: int = 6
) -> dict[str, pd.DataFrame]:
    output: dict[str, pd.DataFrame] = {}
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = {
            pool.submit(_fetch_one_daily, code, end_date): code for code in codes
        }
        for future in as_completed(futures):
            key, frame = future.result()
            if not frame.empty:
                output[key] = frame
    return output


def _chunks(values: Sequence[str], size: int = 8) -> Iterable[list[str]]:
    for start in range(0, len(values), size):
        yield list(values[start : start + size])


def fetch_clickhouse_history(
    codes: Sequence[str], trade_dates: Sequence[str]
) -> tuple[dict[str, dict[str, dict]], dict[str, dict[str, dict]]]:
    """Return full-day transactions and split-detection inputs by code/date."""
    from core.ch_query_gateway import (
        QueryPolicy,
        create_readonly_client,
        execute_one_day,
    )

    dates = tuple(
        datetime.strptime(value.replace("-", ""), "%Y%m%d").date().isoformat()
        for value in trade_dates
    )
    history: dict[str, dict[str, dict]] = {bare(code): {} for code in codes}
    split_state: dict[tuple[str, str], dict] = {}
    policy = QueryPolicy(
        batch_size=8,
        max_execution_time=120,
        max_result_rows=50000,
        retries=2,
    )
    client = create_readonly_client(policy)
    try:
        markets = (
            (
                [bare(code) for code in codes if bare(code).startswith("6")],
                "share.ngts_tick",
                "Price",
                "Volume",
                "TickTime",
                "TickType='T'",
            ),
            (
                [
                    bare(code)
                    for code in codes
                    if bare(code).startswith(("0", "3"))
                ],
                "share.trans",
                "TradePrice",
                "TradeVolume",
                "TradeTime",
                "ExecType='1'",
            ),
        )
        for market_codes, table, price, volume, event_time, event_filter in markets:
            for batch in _chunks(market_codes):
                for one_day in dates:
                    total_rows = execute_one_day(
                        client,
                        f"""
                        SELECT SecurityID,TradeDate,count(),
                               countIf(BuyNo>SellNo),countIf(BuyNo<SellNo),
                               sumIf({price}*{volume},BuyNo>SellNo),
                               sumIf({price}*{volume},BuyNo<SellNo),
                               sumIf({price}*{volume},
                                     BuyNo>SellNo AND {price}*{volume}>=300000),
                               sumIf({price}*{volume},
                                     BuyNo<SellNo AND {price}*{volume}>=300000),
                               avgIf({price},
                                     BuyNo<SellNo AND {price}*{volume}>=500000),
                               avgIf({price},
                                     BuyNo<SellNo AND {price}*{volume}<500000)
                        FROM {table}
                        PREWHERE TradeDate=toDate(%(trade_date)s)
                        WHERE SecurityID IN %(codes)s AND {event_filter}
                          AND BuyNo>0 AND SellNo>0
                        GROUP BY SecurityID,TradeDate
                        """,
                        trade_date=one_day,
                        codes=batch,
                        policy=policy,
                    )
                    for row in total_rows:
                        code, day = bare(row[0]), str(row[1])
                        buy_count, sell_count = int(row[3]), int(row[4])
                        buy_amount = float(row[5] or 0)
                        sell_amount = float(row[6] or 0)
                        big_buy, big_sell = float(row[7] or 0), float(row[8] or 0)
                        history[code][day] = {
                            "total": int(row[2]),
                            "buy_cnt": buy_count,
                            "sell_cnt": sell_count,
                            "buy_amt": buy_amount,
                            "sell_amt": sell_amount,
                            "net_amt": buy_amount - sell_amount,
                            "bs_ratio": round(buy_count / max(1, sell_count), 2),
                            "big_buy_amt": big_buy,
                            "big_sell_amt": big_sell,
                            "big_net_amt": big_buy - big_sell,
                            "source": "ClickHouse",
                            "window_scope": "full_session_cumulative",
                        }
                        split_state[(code, day)] = {
                            "b": 0,
                            "s": 0,
                            "heavy": 0,
                            "big": float(row[9]) if row[9] else None,
                            "small": float(row[10]) if row[10] else None,
                        }
                    cluster_rows = execute_one_day(
                        client,
                        f"""
                        SELECT SecurityID,TradeDate,
                               countIf(direction=1 AND cnt>=5),
                               countIf(direction=-1 AND cnt>=5)
                        FROM (
                          SELECT SecurityID,TradeDate,{event_time},
                                 if(BuyNo>SellNo,1,-1) direction,count() cnt
                          FROM {table}
                          PREWHERE TradeDate=toDate(%(trade_date)s)
                          WHERE SecurityID IN %(codes)s AND {event_filter}
                            AND BuyNo!=SellNo AND BuyNo>0 AND SellNo>0
                            AND formatDateTime({event_time},'%%H%%i%%s')
                                NOT BETWEEN '092500' AND '093100'
                          GROUP BY SecurityID,TradeDate,{event_time},direction
                        )
                        GROUP BY SecurityID,TradeDate
                        """,
                        trade_date=one_day,
                        codes=batch,
                        policy=policy,
                    )
                    for code, day, buy_clusters, sell_clusters in cluster_rows:
                        state = split_state.setdefault(
                            (bare(code), str(day)),
                            {"b": 0, "s": 0, "heavy": 0, "big": None, "small": None},
                        )
                        state["b"], state["s"] = int(buy_clusters), int(sell_clusters)
                    heavy_rows = execute_one_day(
                        client,
                        f"""
                        SELECT SecurityID,TradeDate,count()
                        FROM (
                          SELECT SecurityID,TradeDate,round({price},1) tick,
                                 count() cnt,
                                 sumIf({volume},BuyNo<SellNo)
                                   -sumIf({volume},BuyNo>SellNo) net_sell
                          FROM {table}
                          PREWHERE TradeDate=toDate(%(trade_date)s)
                          WHERE SecurityID IN %(codes)s AND {event_filter}
                            AND BuyNo!=SellNo AND BuyNo>0 AND SellNo>0
                          GROUP BY SecurityID,TradeDate,tick
                          HAVING cnt>50 AND net_sell>5000
                        )
                        GROUP BY SecurityID,TradeDate
                        """,
                        trade_date=one_day,
                        codes=batch,
                        policy=policy,
                    )
                    for code, day, heavy in heavy_rows:
                        state = split_state.setdefault(
                            (bare(code), str(day)),
                            {"b": 0, "s": 0, "heavy": 0, "big": None, "small": None},
                        )
                        state["heavy"] = int(heavy)
    finally:
        client.disconnect()
    splits: dict[str, dict[str, dict]] = {bare(code): {} for code in codes}
    for (code, day), state in split_state.items():
        splits[code][day] = _split_result(
            state["b"], state["s"], state["heavy"], state["big"], state["small"]
        )
    return history, splits


def snapshot_for_date(
    *,
    universe: Universe,
    names: Mapping[str, str],
    target_date: str,
    daily_master: Mapping[str, pd.DataFrame],
    history: Mapping[str, Mapping[str, dict]],
    splits: Mapping[str, Mapping[str, dict]],
) -> RealtimeSnapshot:
    iso = datetime.strptime(target_date.replace("-", ""), "%Y%m%d").date().isoformat()
    compact = iso.replace("-", "")
    daily: dict[str, pd.DataFrame] = {}
    rt_rows = []
    local = {}
    local_splits = {}
    status = {}
    for stock_code in universe.codes:
        key = norm(stock_code)
        code = bare(stock_code)
        frame = daily_master.get(key)
        if frame is not None and not frame.empty:
            selected = frame[frame["trade_date"].astype(str) <= compact].copy()
            if not selected.empty:
                daily[key] = selected.tail(60).reset_index(drop=True)
                row = selected.iloc[-1]
                if str(row["trade_date"]) == compact:
                    rt_rows.append(
                        {
                            "ts_code": key,
                            "name": names.get(code, code),
                            "pre_close": float(row["pre_close"]),
                            "close": float(row["close"]),
                            "vol": float(row.get("vol") or 0),
                            "amount": float(row.get("amount") or 0),
                        }
                    )
        day_history = history.get(code, {})
        if iso in day_history:
            local[code] = dict(day_history[iso])
        local_splits[code] = dict((splits.get(code, {}) or {}).get(iso, {}))
        present = iso in day_history
        status[code] = {
            "trans_count": int(day_history.get(iso, {}).get("total", 0)),
            "trans_trade_date": iso if present else None,
            "trans_latest_at": f"{iso}T15:00:00+08:00" if present else None,
            "order_count": 0,
            "order_trade_date": None,
            "order_latest_at": None,
        }
    created = datetime.combine(
        datetime.strptime(iso, "%Y-%m-%d").date(),
        dt_time(15, 1),
    ).astimezone().isoformat()
    return RealtimeSnapshot(
        universe=Universe(universe.stocks, f"{universe.version}:{iso}"),
        created_at=created,
        daily=daily,
        rt=pd.DataFrame(rt_rows),
        local_trans=local,
        local_orders={code: {} for code in names},
        splits=local_splits,
        history={
            code: {
                day: dict(value)
                for day, value in values.items()
                if day <= iso
            }
            for code, values in history.items()
        },
        l2_status=status,
        l2_health={
            "covered_codes": len(local),
            "latest_created_at_utc": f"{iso}T15:00:00+08:00",
        },
        rt_started_at=f"{iso}T15:00:00+08:00",
        rt_completed_at=f"{iso}T15:00:01+08:00",
        timings={},
    )


class _DummyConnection:
    def commit(self):
        return None

    def close(self):
        return None


@contextlib.contextmanager
def isolated_engine_inputs(
    snapshot: RealtimeSnapshot,
    target_date: str,
    names: Mapping[str, str],
):
    """Patch data boundaries only; the locked scoring file stays byte-identical."""
    # ``core.system_logger`` is a retired SQLite side-effect module: importing
    # it creates/opens the legacy database before this context can patch its
    # write function.  Install a no-op module for the isolated engine run so
    # snapshot production remains PostgreSQL-only.
    previous_logger_module = sys.modules.get("core.system_logger")
    logger_mod = types.ModuleType("core.system_logger")
    logger_mod.log_analysis = lambda *args, **kwargs: None
    sys.modules["core.system_logger"] = logger_mod
    import datetime as datetime_module
    import tushare
    import core.analysis_pipeline as trail_mod
    import core.l2_data_service as l2_mod
    import core.split_detector as split_mod
    import core.trading_day_checker as calendar_mod
    import core.tushare_proxy as proxy_mod
    import youzi.db as youzi_db
    from youzi.shadow import core as shadow_mod

    target_iso = datetime.strptime(
        target_date.replace("-", ""), "%Y%m%d"
    ).date().isoformat()
    ordered_days = sorted(
        {
            day
            for values in snapshot.history.values()
            for day in values
            if day <= target_iso
        }
    )
    delegate = get_proxy()
    originals = {
        "datetime_class": datetime_module.datetime,
        "get_proxy": proxy_mod.get_proxy,
        "pro_api": tushare.pro_api,
        "get_trans": l2_mod.get_trans,
        "get_multi": l2_mod.get_trans_multi_day,
        "get_order": l2_mod.get_local_order_today,
        "split": split_mod.detect_order_splitting,
        "prev_day": calendar_mod.get_prev_trading_day,
        "trail": trail_mod.record_analysis_trail,
        "ensure_trail": trail_mod.ensure_trail_table,
        "shadow_record": shadow_mod.record,
        "shadow_ensure": shadow_mod.ensure,
        "youzi_conn": youzi_db.get_conn,
        "sqlite_connect": sqlite3.connect,
        "open": builtins.open,
    }

    fixed_now = datetime.combine(
        datetime.strptime(target_iso, "%Y-%m-%d").date(),
        dt_time(15, 5),
    )

    class HistoricalDateTime(originals["datetime_class"]):
        """Historical replay clock; production core bytes remain untouched."""

        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return cls.fromtimestamp(fixed_now.timestamp())
            return cls.fromtimestamp(fixed_now.timestamp(), tz)

        @classmethod
        def today(cls):
            return cls.fromtimestamp(fixed_now.timestamp())

    def get_trans(code, requested_date=None):
        code = bare(code)
        if requested_date is None:
            return dict(snapshot.local_trans.get(code, {}))
        day = str(requested_date)[:10]
        return dict(snapshot.history.get(code, {}).get(day, {}))

    def get_multi(code, days=6):
        values = snapshot.history.get(bare(code), {})
        selected = sorted(values)[-int(days) :]
        return [{"date": day, **dict(values[day])} for day in selected]

    def previous_day(reference=None, *_):
        if reference is None:
            return target_iso.replace("-", "")
        ref = datetime.strptime(str(reference).replace("-", "")[:8], "%Y%m%d").date().isoformat()
        prior = [day for day in ordered_days if day < ref]
        if prior:
            return prior[-1].replace("-", "")
        return (datetime.strptime(ref, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y%m%d")

    rows = [
        (norm(code), str(names.get(code, code)).replace("'", "''"), "monitor")
        for code in names
    ]
    values_sql = ",".join(
        "('" + code.replace("'", "''") + "','" + name + "','" + pool + "')"
        for code, name, pool in rows
    )
    expected_db = str(DB_PATH).replace("\\", "/").lower()

    def isolated_connect(database, *args, **kwargs):
        is_legacy_core_db = (
            str(database).replace("\\", "/").lower() == expected_db
        )
        # The locked engine still opens its historical SQLite path to read
        # watchlist/holdings.  Supply those relations from an isolated
        # in-memory database populated from the PostgreSQL universe instead
        # of touching the retired file.
        conn = originals["sqlite_connect"](
            ":memory:" if is_legacy_core_db else database,
            *args,
            **kwargs,
        )
        if is_legacy_core_db:
            conn.execute(
                "CREATE TEMP VIEW watchlist(code,name,pool_type,is_active) AS "
                "SELECT column1,column2,column3,1 FROM (VALUES "
                + values_sql
                + ")"
            )
            conn.execute(
                "CREATE TEMP VIEW holdings(code,action,ts) AS "
                "SELECT NULL,NULL,NULL WHERE 0"
            )
        return conn

    discard_path = STATE_DIR / "_discarded_tmp_top5.json"

    def isolated_open(file, *args, **kwargs):
        normalized = str(file).replace("\\", "/").lower()
        if normalized == "./tmp_top5.json":
            return originals["open"](discard_path, *args, **kwargs)
        return originals["open"](file, *args, **kwargs)

    proxy_mod.get_proxy = lambda: SnapshotProxy(snapshot)
    tushare.pro_api = lambda *args, **kwargs: SnapshotRTPro(snapshot, delegate)
    l2_mod.get_trans = get_trans
    l2_mod.get_trans_multi_day = get_multi
    l2_mod.get_local_order_today = lambda code: dict(
        snapshot.local_orders.get(bare(code), {})
    )
    split_mod.detect_order_splitting = lambda code, day: dict(
        snapshot.splits.get(bare(code), {})
    )
    calendar_mod.get_prev_trading_day = previous_day
    trail_mod.record_analysis_trail = lambda *args, **kwargs: None
    trail_mod.ensure_trail_table = lambda: None
    shadow_mod.record = lambda *args, **kwargs: None
    shadow_mod.ensure = lambda *args, **kwargs: None
    youzi_db.get_conn = lambda: _DummyConnection()
    sqlite3.connect = isolated_connect
    builtins.open = isolated_open
    datetime_module.datetime = HistoricalDateTime
    try:
        yield
    finally:
        datetime_module.datetime = originals["datetime_class"]
        proxy_mod.get_proxy = originals["get_proxy"]
        tushare.pro_api = originals["pro_api"]
        l2_mod.get_trans = originals["get_trans"]
        l2_mod.get_trans_multi_day = originals["get_multi"]
        l2_mod.get_local_order_today = originals["get_order"]
        split_mod.detect_order_splitting = originals["split"]
        calendar_mod.get_prev_trading_day = originals["prev_day"]
        trail_mod.record_analysis_trail = originals["trail"]
        trail_mod.ensure_trail_table = originals["ensure_trail"]
        shadow_mod.record = originals["shadow_record"]
        shadow_mod.ensure = originals["shadow_ensure"]
        youzi_db.get_conn = originals["youzi_conn"]
        sqlite3.connect = originals["sqlite_connect"]
        builtins.open = originals["open"]
        if previous_logger_module is None:
            sys.modules.pop("core.system_logger", None)
        else:
            sys.modules["core.system_logger"] = previous_logger_module
        discard_path.unlink(missing_ok=True)


def run_locked_engine(
    snapshot: RealtimeSnapshot,
    target_date: str,
    names: Mapping[str, str],
) -> tuple[list[dict], dict]:
    verify_locked_engine()
    expected = {bare(code) for code in snapshot.universe.codes}
    iso = datetime.strptime(
        target_date.replace("-", ""), "%Y%m%d"
    ).date().isoformat()
    historical = iso < date.today().isoformat()
    quality_now = datetime.combine(
        datetime.strptime(iso, "%Y-%m-%d").date(),
        dt_time(15, 5),
    ).astimezone() if historical else datetime.now().astimezone()
    quality = evaluate_snapshot(
        codes=snapshot.universe.codes,
        daily=snapshot.daily,
        rt=snapshot.rt,
        l2_status=snapshot.l2_status,
        history=snapshot.history,
        splits=snapshot.splits,
        target_trade_date=iso,
        now=quality_now,
        phase="post_close",
        rt_started_at=snapshot.rt_started_at,
        rt_completed_at=snapshot.rt_completed_at,
        policy=QualityPolicy(
            min_daily_rows=1,
            min_global_coverage_ratio=0.0,
            require_order_stream=False,
            require_history=False,
            require_split_inputs=False,
        ),
    )
    passed_codes = {
        code
        for code, evidence in quality.get("per_code", {}).items()
        if evidence.get("passed")
    }
    with isolated_engine_inputs(snapshot, target_date, names):
        # 2026-08-06: force-reload split_detector after pyc fixes
        import importlib
        if 'core.split_detector' in sys.modules:
            importlib.reload(sys.modules['core.split_detector'])
        namespace = runpy.run_path(str(ENGINE), run_name="__v52_daily_snapshot__")
        results = list(namespace.get("results") or [])
        original_codes = {bare(item.get("code")) for item in results}
        supplemental_codes = {
            code
            for code in passed_codes - original_codes
            if _daily_pct(snapshot, code, target_date) >= LIMIT_UP_THRESHOLD
        }
        if supplemental_codes:
            history_namespace = run_history_engine(ENGINE, ENGINE_SHA256)
            history_results = {
                bare(item.get("code")): dict(item)
                for item in history_namespace.get("results") or []
                if bare(item.get("code")) in supplemental_codes
            }
            for code in sorted(supplemental_codes):
                item = history_results.get(code)
                if not item:
                    continue
                item["limit_up"] = True
                item["execution_eligible"] = False
                item["score_origin"] = LIMIT_UP_ADAPTER_VERSION
                results.append(item)
    results = [
        item for item in results if bare(item.get("code")) in passed_codes
    ]
    for item in results:
        item["l2_date"] = iso
        item["snapshot_provenance"] = {
            "producer": PIPELINE_VERSION,
            "engine_sha256": ENGINE_SHA256,
            "l2_source": "ClickHouse" if iso < date.today().isoformat() else "PostgreSQL",
            "historical_replay": iso < date.today().isoformat(),
            "score_origin": item.get("score_origin", "locked_engine"),
        }
    quality.update({
        "complete_input_count": int(quality["complete_count"]),
        "input_coverage": float(quality["coverage_ratio"]),
        "failed_input_codes": list(quality["failed_codes"]),
        "result_count": len(results),
        "result_codes": sorted({bare(item.get("code")) for item in results}),
        "limit_up_supplement_count": sum(
            item.get("score_origin") == LIMIT_UP_ADAPTER_VERSION for item in results
        ),
        "limit_up_supplement_codes": sorted(
            bare(item.get("code"))
            for item in results
            if item.get("score_origin") == LIMIT_UP_ADAPTER_VERSION
        ),
        "limit_up_adapter_version": LIMIT_UP_ADAPTER_VERSION,
        "engine_sha256": ENGINE_SHA256,
        "core_modified": False,
    })
    return results, quality


def _daily_pct(snapshot: RealtimeSnapshot, code: str, target_date: str) -> float:
    """Read the target day's unadjusted daily return from isolated inputs."""
    normalized_target = target_date.replace("-", "")[:8]
    frame = next(
        (
            value
            for key, value in snapshot.daily.items()
            if bare(key) == bare(code)
        ),
        None,
    )
    if frame is None or frame.empty:
        return float("-inf")
    rows = frame
    if "trade_date" in rows.columns:
        trade_dates = rows["trade_date"].astype(str).str.replace("-", "", regex=False)
        selected = rows.loc[trade_dates == normalized_target]
        if not selected.empty:
            rows = selected
    row = rows.iloc[-1]
    try:
        pct = float(row.get("pct_chg"))
        if pd.notna(pct):
            return pct
    except (TypeError, ValueError):
        pass
    try:
        close = float(row.get("close"))
        pre_close = float(row.get("pre_close"))
        return (close / pre_close - 1.0) * 100.0 if pre_close else float("-inf")
    except (TypeError, ValueError, ZeroDivisionError):
        return float("-inf")


def persist_results(
    target_date: str, results: Sequence[Mapping], names: Mapping[str, str]
) -> dict:
    iso = datetime.strptime(
        target_date.replace("-", ""), "%Y%m%d"
    ).date().isoformat()
    timestamp = f"{iso}T15:05:00+08:00"
    inserted = updated = 0
    with connection() as conn:
        with conn.cursor() as cur:
            for item in results:
                code = bare(item.get("code"))
                score = int(item.get("score") or 0)
                tag = "GREEN" if score >= 75 else ("WATCH" if score >= 60 else "SKIP")
                execution_blocked = item.get("execution_eligible") is False
                final_action = (
                    "BLOCKED_LIMIT_UP"
                    if execution_blocked
                    else ("RECOMMEND" if score >= 75 else tag)
                )
                final_notes = (
                    "[v5.2] limit-up history score; execution blocked"
                    if execution_blocked
                    else "[v5.2] locked-engine daily snapshot"
                )
                raw = json.dumps(dict(item), ensure_ascii=False, default=str)
                cur.execute(
                    """
                    SELECT id FROM analysis_trail
                    WHERE split_part(stock_code,'.',1)=%s
                      AND pipeline_version=%s
                      AND v5_raw_json->>'l2_date'=%s
                    ORDER BY id DESC LIMIT 1
                    """,
                    (code, PIPELINE_VERSION, iso),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        """
                        UPDATE analysis_trail
                        SET ts=%s,stock_name=%s,v5_raw_json=%s::jsonb,
                            v5_score=%s,v5_tags=%s,final_score=%s,
                            final_action=%s,final_notes=%s
                        WHERE id=%s
                        """,
                        (
                            timestamp,
                            names.get(code, item.get("name") or code),
                            raw,
                            score,
                            tag,
                            score,
                            final_action,
                            final_notes,
                            row[0],
                        ),
                    )
                    updated += 1
                else:
                    cur.execute(
                        """
                        INSERT INTO analysis_trail(
                          ts,stock_code,stock_name,v5_raw_json,v5_score,v5_tags,
                          final_score,final_action,final_notes,pipeline_version
                        )
                        VALUES(%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s)
                        """,
                        (
                            timestamp,
                            norm(code),
                            names.get(code, item.get("name") or code),
                            raw,
                            score,
                            tag,
                            score,
                            final_action,
                            final_notes,
                            PIPELINE_VERSION,
                        ),
                    )
                    inserted += 1
        conn.commit()
    return {"inserted": inserted, "updated": updated}


def produce_historical(
    trade_dates: Sequence[str], *, workers: int = 6, persist: bool = True,
    locked_pool: bool = False, trend_reserve_pool: bool = False,
) -> list[dict]:
    if locked_pool and trend_reserve_pool:
        raise ValueError("historical universe scopes are mutually exclusive")
    if trend_reserve_pool:
        universe, names = load_trend_reserve_pool()
        scope = "trend_reserve"
    elif locked_pool:
        universe, names = load_locked_pool()
        scope = "locked_pool"
    else:
        universe, names = load_pool()
        scope = "mqtt_pool"
    dates = [
        datetime.strptime(value.replace("-", ""), "%Y%m%d").strftime("%Y%m%d")
        for value in trade_dates
    ]
    master = fetch_daily_master(
        [bare(code) for code in universe.codes], max(dates), workers
    )
    calendar_dates = recent_trade_dates(
        get_proxy(),
        as_of=datetime.strptime(max(dates), "%Y%m%d").date(),
        count=max(8, len(dates) + 3),
    )
    history, splits = fetch_clickhouse_history(
        universe.codes, calendar_dates
    )
    reports = []
    for target in sorted(dates):
        snapshot = snapshot_for_date(
            universe=universe,
            names=names,
            target_date=target,
            daily_master=master,
            history=history,
            splits=splits,
        )
        results, quality = run_locked_engine(snapshot, target, names)
        write_stats = (
            persist_results(target, results, names)
            if persist and quality["quality_passed"]
            else {
                "inserted": 0,
                "updated": 0,
                "skipped": "quality_gate_failed" if persist else "dry_run",
            }
        )
        payload = {
            "schema_version": 1,
            "completed_at": datetime.now().astimezone().isoformat(),
            "pool_version": snapshot.universe.version,
            "quality": quality,
            "results": results,
            "write_stats": write_stats,
        }
        archive = ARCHIVE_DIR / (
            f"v52_reserve_{target}_close.json"
            if trend_reserve_pool else
            f"v52_locked_{target}_close.json"
            if locked_pool else f"v52_{target}_close.json"
        )
        atomic_json(archive, payload)
        reports.append(
            {
                "trade_date": target,
                "quality": quality,
                "write_stats": write_stats,
                "archive": str(archive),
            }
        )
    atomic_json(
        HEALTH_PATH,
        {
            "status": "ready"
            if all(item["quality"]["quality_passed"] for item in reports)
            else "partial",
            "heartbeat_at": datetime.now().astimezone().isoformat(),
            "mode": "historical_backfill",
            "scope": scope,
            "reports": reports,
        },
    )
    return reports


def produce_current(*, persist: bool = True) -> dict:
    now = datetime.now().astimezone()
    if now.time() < dt_time(15, 0):
        raise RuntimeError("daily close snapshot may only run after 15:00")
    latest_open = recent_trade_dates(get_proxy(), as_of=now.date(), count=1)[0]
    if latest_open != now.strftime("%Y%m%d"):
        raise RuntimeError(
            f"{now.date().isoformat()} is not an open trading day; daily snapshot skipped"
        )
    universe, names = load_pool()
    snapshot = build_snapshot(
        DB_PATH, daily_workers=6, include_daily=False
    )
    # A bare ProxyPro ``limit`` call can return an old page.  Formal scoring
    # always replaces it with an explicit unadjusted start/end-date window.
    current_daily = fetch_daily_master(
        [bare(code) for code in universe.codes],
        now.strftime("%Y%m%d"),
        workers=6,
    )
    snapshot = replace(
        snapshot,
        universe=Universe(universe.stocks, universe.version),
        daily=current_daily,
    )
    target = now.strftime("%Y%m%d")
    results, quality = run_locked_engine(snapshot, target, names)
    write_stats = (
        persist_results(target, results, names)
        if persist and quality["quality_passed"]
        else {
            "inserted": 0,
            "updated": 0,
            "skipped": "quality_gate_failed" if persist else "dry_run",
        }
    )
    payload = {
        "schema_version": 1,
        "completed_at": datetime.now().astimezone().isoformat(),
        "pool_version": snapshot.universe.version,
        "quality": quality,
        "results": results,
        "write_stats": write_stats,
    }
    archive = ARCHIVE_DIR / f"v52_{target}_close.json"
    atomic_json(archive, payload)
    if quality["quality_passed"]:
        atomic_json(REALTIME_LATEST_PATH, payload)
    atomic_json(
        HEALTH_PATH,
        {
            "status": "ready" if quality["quality_passed"] else "partial",
            "heartbeat_at": datetime.now().astimezone().isoformat(),
            "mode": "daily_close",
            "report": {
                "trade_date": target,
                "quality": quality,
                "write_stats": write_stats,
                "archive": str(archive),
            },
        },
    )
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", nargs="*", metavar="YYYYMMDD")
    parser.add_argument("--daily", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--locked-pool", action="store_true")
    parser.add_argument("--allow-degraded", action="store_true")
    args = parser.parse_args()
    with producer_lock():
        if args.backfill is not None:
            dates = args.backfill or recent_trade_dates(
                get_proxy(), as_of=date.today() - timedelta(days=1), count=5
            )
            reports = produce_historical(
                dates, workers=args.workers, persist=not args.dry_run,
                locked_pool=args.locked_pool,
            )
            print(json.dumps(reports, ensure_ascii=False, default=str))
            return 0 if all(
                report["quality"]["quality_passed"] for report in reports
            ) else 1
        if args.daily:
            payload = produce_current(persist=not args.dry_run)
            print(
                json.dumps(
                    {
                        "quality": payload["quality"],
                        "write_stats": payload["write_stats"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0 if payload["quality"]["quality_passed"] else 1
    parser.error("choose --backfill or --daily")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
