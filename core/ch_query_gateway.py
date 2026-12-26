# -*- coding: utf-8 -*-
"""Bounded, read-only ClickHouse access for historical Level-2 data.

Raw tick queries are partitioned by one trade date and a small code batch.
The gateway owns connection limits, exchange routing, retry policy and
adaptive batch splitting.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import logging
import os
import time
from typing import Callable, Iterable, Mapping, Sequence


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class QueryPolicy:
    batch_size: int = 20
    max_threads: int = 2
    max_execution_time: int = 45
    max_memory_usage: int = 1_200_000_000
    max_result_rows: int = 100_000
    retries: int = 2
    retry_backoff_seconds: float = 1.0
    minimum_batch_size: int = 1


@dataclass(frozen=True)
class MarketSchema:
    market: str
    table: str
    event_time: str
    price: str
    volume: str
    transaction_filter: str


SHANGHAI = MarketSchema(
    "SH", "share.ngts_tick", "TickTime", "Price", "Volume", "TickType='T'"
)
SHENZHEN = MarketSchema(
    "SZ", "share.trans", "TradeTime", "TradePrice", "TradeVolume", "ExecType='1'"
)


def bare_code(value: object) -> str:
    text = str(value or "").strip().upper()
    for suffix in (".XSHG", ".XSHE", ".SH", ".SZ"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    if len(text) != 6 or not text.isdigit():
        raise ValueError(f"invalid A-share code: {value!r}")
    return text


def schema_for_code(value: object) -> MarketSchema:
    code = bare_code(value)
    if code.startswith("6"):
        return SHANGHAI
    if code.startswith(("0", "3")):
        return SHENZHEN
    raise ValueError(f"unsupported A-share market code: {value!r}")


def normalize_trade_date(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return datetime.strptime(str(value or "").strip().replace("-", ""), "%Y%m%d").date().isoformat()


def split_by_market(codes: Iterable[object]) -> dict[str, list[str]]:
    output = {"SH": [], "SZ": []}
    for code in sorted({bare_code(value) for value in codes}):
        output[schema_for_code(code).market].append(code)
    return output


def _password() -> str:
    for key in ("CLICKHOUSE_PASSWORD", "CLICKHOUSE_PWD", "CH_PASSWORD"):
        value = os.getenv(key)
        if value:
            return value
    raise RuntimeError("Configure CLICKHOUSE_PASSWORD for read-only queries")


def create_readonly_client(policy: QueryPolicy = QueryPolicy()):
    from clickhouse_driver import Client

    return Client(
        host=os.getenv("CLICKHOUSE_HOST", os.getenv("CH_HOST", "localhost")),
        port=int(os.getenv("CLICKHOUSE_NATIVE_PORT", os.getenv("CH_PORT", "9000"))),
        user=os.getenv("CLICKHOUSE_USER", os.getenv("CH_USER", "hisdata127")),
        password=_password(),
        database=os.getenv("CLICKHOUSE_DB", os.getenv("CH_DB", "share")),
        connect_timeout=10,
        send_receive_timeout=policy.max_execution_time + 10,
        settings={
            "readonly": 1,
            "max_threads": policy.max_threads,
            "max_execution_time": policy.max_execution_time,
            "max_memory_usage": policy.max_memory_usage,
            "max_result_rows": policy.max_result_rows,
            "result_overflow_mode": "throw",
        },
    )


def validate_bounded_sql(sql: str, code_count: int, maximum: int) -> None:
    normalized = " ".join(sql.upper().split())
    if "PREWHERE TRADEDATE" not in normalized:
        raise ValueError("ClickHouse query rejected: missing TradeDate PREWHERE")
    if "SECURITYID IN" not in normalized:
        raise ValueError("ClickHouse query rejected: missing SecurityID batch")
    if code_count <= 0 or code_count > maximum:
        raise ValueError(f"ClickHouse query rejected: invalid code batch {code_count}>{maximum}")
    banned = (
        "ORDER BY TRADETIME",
        "ORDER BY TICKTIME",
        "SELECT DISTINCT TRADEDATE",
        "SELECT * FROM SHARE.",
    )
    if any(token in normalized for token in banned):
        raise ValueError("ClickHouse query rejected: unsafe raw-table operation")


def _resource_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(
        token in message
        for token in (
            "memory limit", "memorytracker", "timeout", "time limit",
            "too many rows", "networkerror", "socket", "connection reset",
        )
    )


def execute_one_day(
    client,
    sql: str,
    *,
    trade_date: object,
    codes: Sequence[object],
    policy: QueryPolicy = QueryPolicy(),
    extra_params: Mapping | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list:
    """Execute one bounded query; halve resource-heavy batches on failure."""
    normalized_codes = [bare_code(code) for code in codes]
    validate_bounded_sql(sql, len(normalized_codes), policy.batch_size)
    params = dict(extra_params or {})
    params.update(
        {
            "trade_date": normalize_trade_date(trade_date),
            "codes": tuple(normalized_codes),
        }
    )
    last: Exception | None = None
    for attempt in range(policy.retries + 1):
        started = time.monotonic()
        try:
            rows = list(client.execute(sql, params))
            elapsed = time.monotonic() - started
            if elapsed >= max(5.0, policy.max_execution_time * 0.7):
                LOGGER.warning(
                    "slow ClickHouse query date=%s codes=%s elapsed=%.2fs",
                    params["trade_date"], len(normalized_codes), elapsed,
                )
            return rows
        except Exception as exc:
            last = exc
            if not _resource_error(exc):
                raise
            if len(normalized_codes) > max(1, policy.minimum_batch_size):
                midpoint = len(normalized_codes) // 2
                LOGGER.warning(
                    "splitting ClickHouse batch date=%s codes=%s error=%s",
                    params["trade_date"], len(normalized_codes), type(exc).__name__,
                )
                return execute_one_day(
                    client, sql, trade_date=params["trade_date"],
                    codes=normalized_codes[:midpoint], policy=policy,
                    extra_params=extra_params, sleep_fn=sleep_fn,
                ) + execute_one_day(
                    client, sql, trade_date=params["trade_date"],
                    codes=normalized_codes[midpoint:], policy=policy,
                    extra_params=extra_params, sleep_fn=sleep_fn,
                )
            if attempt >= policy.retries:
                raise
            sleep_fn(policy.retry_backoff_seconds * (attempt + 1))
    assert last is not None
    raise last


def execute_days_batched(
    client,
    sql: str,
    *,
    trade_dates: Sequence[object],
    codes: Sequence[object],
    policy: QueryPolicy = QueryPolicy(),
    extra_params: Mapping | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list:
    """Execute dates serially and codes in bounded batches."""
    normalized = sorted({bare_code(code) for code in codes})
    output = []
    for trade_date in trade_dates:
        for start in range(0, len(normalized), policy.batch_size):
            output.extend(
                execute_one_day(
                    client, sql, trade_date=trade_date,
                    codes=normalized[start : start + policy.batch_size],
                    policy=policy, extra_params=extra_params, sleep_fn=sleep_fn,
                )
            )
    return output


SH_TRANSACTION_FLOW_SQL = """
SELECT SecurityID,count(),countIf(BuyNo>SellNo),countIf(BuyNo<SellNo),
       sumIf(Price*Volume,BuyNo>SellNo),
       sumIf(Price*Volume,BuyNo<SellNo),
       sumIf(Price*Volume,BuyNo>SellNo AND Price*Volume>=%(big_amount)s),
       sumIf(Price*Volume,BuyNo<SellNo AND Price*Volume>=%(big_amount)s),
       max(TickTime)
FROM share.ngts_tick
PREWHERE TradeDate=toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s
  AND TickType='T' AND BuyNo>0 AND SellNo>0
GROUP BY SecurityID
"""

SZ_TRANSACTION_FLOW_SQL = """
SELECT SecurityID,count(),countIf(BuyNo>SellNo),countIf(BuyNo<SellNo),
       sumIf(TradePrice*TradeVolume,BuyNo>SellNo),
       sumIf(TradePrice*TradeVolume,BuyNo<SellNo),
       sumIf(TradePrice*TradeVolume,
             BuyNo>SellNo AND TradePrice*TradeVolume>=%(big_amount)s),
       sumIf(TradePrice*TradeVolume,
             BuyNo<SellNo AND TradePrice*TradeVolume>=%(big_amount)s),
       max(TradeTime)
FROM share.trans
PREWHERE TradeDate=toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s
  AND ExecType='1' AND BuyNo>0 AND SellNo>0
GROUP BY SecurityID
"""


SH_FIVE_MINUTE_BARS_SQL = """
SELECT SecurityID,toStartOfInterval(TickTime,INTERVAL 5 minute) bucket,
       argMin(Price,tuple(TickTime,toUInt64(MainSeq),toUInt64(SubSeq),toFloat64(Price))),max(Price),min(Price),
       argMax(Price,tuple(TickTime,toUInt64(MainSeq),toUInt64(SubSeq),toFloat64(Price))),
       sum(Volume),sum(Price*Volume),
       sumIf(Price*Volume,TradeBSFlag='B'),
       sumIf(Price*Volume,TradeBSFlag='S'),
       sumIf(Price*Volume,TradeBSFlag='B'
             AND Price*Volume>=%(big_amount)s),
       sumIf(Price*Volume,TradeBSFlag='S'
             AND Price*Volume>=%(big_amount)s),
       countIf(TradeBSFlag IN ('B','S')),
       countIf(TradeBSFlag IN ('B','S') AND BuyNo>0 AND SellNo>0),
       countIf(BuyNo>0 AND SellNo>0 AND
               ((TradeBSFlag='B' AND BuyNo<=SellNo) OR
                (TradeBSFlag='S' AND BuyNo>=SellNo))),
       maxIf(TickTime,TradeBSFlag IN ('B','S'))
FROM share.ngts_tick
PREWHERE TradeDate=toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s AND TickType='T'
GROUP BY SecurityID,bucket
"""


SZ_FIVE_MINUTE_BARS_SQL = """
SELECT SecurityID,toStartOfInterval(TradeTime,INTERVAL 5 minute) bucket,
       argMin(TradePrice,tuple(TradeTime,toUInt64(MainSeq),toUInt64(SubSeq),toFloat64(TradePrice))),max(TradePrice),min(TradePrice),
       argMax(TradePrice,tuple(TradeTime,toUInt64(MainSeq),toUInt64(SubSeq),toFloat64(TradePrice))),sum(TradeVolume),
       sum(TradePrice*TradeVolume),
       sumIf(TradePrice*TradeVolume,BuyNo>SellNo AND BuyNo>0 AND SellNo>0),
       sumIf(TradePrice*TradeVolume,BuyNo<SellNo AND BuyNo>0 AND SellNo>0),
       sumIf(TradePrice*TradeVolume,BuyNo>SellNo AND BuyNo>0 AND SellNo>0
             AND TradePrice*TradeVolume>=%(big_amount)s),
       sumIf(TradePrice*TradeVolume,BuyNo<SellNo AND BuyNo>0 AND SellNo>0
             AND TradePrice*TradeVolume>=%(big_amount)s),
       countIf(BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo),
       countIf(BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo),toUInt64(0),
       maxIf(TradeTime,BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo)
FROM share.trans
PREWHERE TradeDate=toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s AND ExecType='1'
GROUP BY SecurityID,bucket
"""


def fetch_transaction_flow(
    codes: Sequence[object],
    trade_dates: Sequence[object],
    *,
    big_amount: float = 1_000_000,
    client=None,
    policy: QueryPolicy = QueryPolicy(),
) -> dict[str, dict[str, dict]]:
    """Return full-session transaction direction, routed by exchange."""
    owned = client is None
    client = client or create_readonly_client(policy)
    output: dict[str, dict[str, dict]] = {}
    try:
        markets = split_by_market(codes)
        for market, sql in (("SH", SH_TRANSACTION_FLOW_SQL), ("SZ", SZ_TRANSACTION_FLOW_SQL)):
            if not markets[market]:
                continue
            rows = execute_days_batched(
                client, sql, trade_dates=trade_dates, codes=markets[market],
                policy=policy, extra_params={"big_amount": float(big_amount)},
            )
            for row in rows:
                code = bare_code(row[0])
                event_date = row[8].date().isoformat()
                buy, sell = float(row[4] or 0), float(row[5] or 0)
                big_buy, big_sell = float(row[6] or 0), float(row[7] or 0)
                output.setdefault(code, {})[event_date] = {
                    "total": int(row[1]),
                    "buy_count": int(row[2]),
                    "sell_count": int(row[3]),
                    "buy_amount": buy,
                    "sell_amount": sell,
                    "net_amount": buy - sell,
                    "big_buy_amount": big_buy,
                    "big_sell_amount": big_sell,
                    "big_net_amount": big_buy - big_sell,
                    "latest_at": row[8],
                    "source": "ClickHouse",
                    "window_scope": "full_session_cumulative",
                }
    finally:
        if owned:
            client.disconnect()
    return output


def fetch_five_minute_bars(
    codes: Sequence[object],
    trade_dates: Sequence[object],
    *,
    big_amount: float = 1_000_000,
    client=None,
    policy: QueryPolicy = QueryPolicy(),
) -> dict[str, dict[str, list[dict]]]:
    """Return bounded five-minute transaction bars, sorted locally by time."""
    owned = client is None
    client = client or create_readonly_client(policy)
    output: dict[str, dict[str, list[dict]]] = {}
    try:
        markets = split_by_market(codes)
        for market, sql in (
            ("SH", SH_FIVE_MINUTE_BARS_SQL),
            ("SZ", SZ_FIVE_MINUTE_BARS_SQL),
        ):
            if not markets[market]:
                continue
            rows = execute_days_batched(
                client, sql, trade_dates=trade_dates, codes=markets[market],
                policy=policy, extra_params={"big_amount": float(big_amount)},
            )
            for row in rows:
                code = bare_code(row[0])
                bucket = row[1]
                event_date = bucket.date().isoformat()
                output.setdefault(code, {}).setdefault(event_date, []).append({
                    "time": bucket,
                    "open": float(row[2]), "high": float(row[3]),
                    "low": float(row[4]), "close": float(row[5]),
                    "volume": int(row[6] or 0), "amount": float(row[7] or 0),
                    "buy_amount": float(row[8] or 0),
                    "sell_amount": float(row[9] or 0),
                    "big_buy_amount": float(row[10] or 0),
                    "big_sell_amount": float(row[11] or 0),
                    "transactions": int(row[12] or 0),
                    "direction_valid_count": int(row[13] or 0),
                    "direction_mismatch_count": int(row[14] or 0),
                    "latest_at": row[15],
                    "direction_source": (
                        "trade_bs_flag_crosschecked_with_order_sequence"
                        if market == "SH" else "exchange_order_sequence"
                    ),
                })
        for by_date in output.values():
            for bars in by_date.values():
                bars.sort(key=lambda bar: bar["time"])
    finally:
        if owned:
            client.disconnect()
    return output
