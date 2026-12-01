# -*- coding: utf-8 -*-
"""低压力ClickHouse日增量采集。

所有远端查询都强制包含单日PREWHERE和股票代码小批次。禁止无界全表SQL。
"""
from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass
from datetime import date
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

from core.ch_mainboard_universe import MainboardStock, bare_code
from core.ch_query_gateway import QueryPolicy
from core.ch_query_gateway import create_readonly_client as _gateway_client


FEATURE_VERSION = "ch-mainboard-v1"


@dataclass(frozen=True)
class QueryLimits:
    flow_batch_size: int = 100
    heavy_batch_size: int = 25
    pause_min_seconds: float = 0.5
    pause_max_seconds: float = 1.2
    max_threads: int = 2
    max_execution_time: int = 45
    max_memory_usage: int = 1_500_000_000
    max_result_rows: int = 100_000
    retries: int = 2


def chunks(values: Sequence, size: int):
    if size <= 0:
        raise ValueError("batch size must be positive")
    for pos in range(0, len(values), size):
        yield list(values[pos:pos + size])


def validate_bounded_sql(sql: str, code_count: int, max_batch_size: int) -> None:
    normalized = " ".join(sql.upper().split())
    if "PREWHERE TRADEDATE" not in normalized:
        raise ValueError("ClickHouse query rejected: missing TradeDate PREWHERE")
    if "SECURITYID IN" not in normalized:
        raise ValueError("ClickHouse query rejected: missing SecurityID batch")
    if code_count <= 0 or code_count > max_batch_size:
        raise ValueError(f"ClickHouse query rejected: invalid code batch {code_count}>{max_batch_size}")
    banned = ("ORDER BY TRADETIME", "ORDER BY TICKTIME", "SELECT DISTINCT TRADEDATE")
    if any(token in normalized for token in banned):
        raise ValueError("ClickHouse query rejected: unbounded raw-table operation")


def _password() -> str:
    value = os.getenv("CLICKHOUSE_PASSWORD") or os.getenv("CLICKHOUSE_PWD") or os.getenv("CH_PASSWORD")
    if value:
        return value
    # 复用工程现有只读连接配置，不在新文件复制凭据。
    from youzi.micro.ch import CH_PASS
    return CH_PASS


def create_readonly_client(limits: QueryLimits):
    return _gateway_client(
        QueryPolicy(
            batch_size=max(limits.flow_batch_size, limits.heavy_batch_size),
            max_threads=limits.max_threads,
            max_execution_time=limits.max_execution_time,
            max_memory_usage=limits.max_memory_usage,
            max_result_rows=limits.max_result_rows,
            retries=limits.retries,
        )
    )


def _pause(limits: QueryLimits, sleep_fn=time.sleep) -> None:
    lo=max(0.0,limits.pause_min_seconds); hi=max(lo,limits.pause_max_seconds)
    sleep_fn(random.uniform(lo,hi))


def _execute_batch(client, sql: str, params: dict, count: int, maximum: int, limits: QueryLimits):
    validate_bounded_sql(sql,count,maximum)
    last=None
    for attempt in range(limits.retries+1):
        try:
            return client.execute(sql,params)
        except Exception as exc:
            last=exc
            if attempt>=limits.retries:
                raise
            time.sleep(min(5.0,1.0+attempt*2.0))
    raise last


FLOW_SQL = """
SELECT SecurityID,
       argMax(BuyTurnover, TradeTime), argMax(SellTurnover, TradeTime),
       max(TradeTime)
FROM share.flow
PREWHERE TradeDate = toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s
GROUP BY SecurityID
"""


def fetch_flow_day(
    client, stocks: Sequence[MainboardStock], trade_date: str,
    limits: QueryLimits = QueryLimits(), sleep_fn=time.sleep,
) -> List[dict]:
    out=[]
    for batch in chunks(list(stocks),limits.flow_batch_size):
        rows=_execute_batch(client,FLOW_SQL,{"trade_date":trade_date,"codes":tuple(s.ch_code for s in batch)},
                            len(batch),limits.flow_batch_size,limits)
        names={s.ch_code:s for s in batch}
        for security_id,buy,sell,source_time in rows:
            stock=names.get(str(security_id))
            if stock is None:
                continue
            buy=list(buy or []); sell=list(sell or [])
            missing=[]
            if len(buy)!=4: missing.append("BuyTurnover")
            if len(sell)!=4: missing.append("SellTurnover")
            buy=(buy+[None]*4)[:4]; sell=(sell+[None]*4)[:4]
            out.append({
                "trade_date":trade_date,"code":stock.code,"name":stock.name,
                "retail_buy":buy[0],"medium_buy":buy[1],"big_buy":buy[2],"institution_buy":buy[3],
                "retail_sell":sell[0],"medium_sell":sell[1],"big_sell":sell[2],"institution_sell":sell[3],
                "source_max_time":str(source_time or ""),"missing_fields":missing,
                "feature_version":FEATURE_VERSION,
            })
        _pause(limits,sleep_fn)
    return out


SH_TICK_SQL = """
SELECT SecurityID,
 sumIf(Price*Volume, BuyNo>SellNo AND TickType='T'),
 sumIf(Price*Volume, BuyNo<SellNo AND TickType='T'),
 sumIf(Price*Volume, BuyNo>SellNo AND TickType='T' AND Price*Volume>=1000000),
 sumIf(Price*Volume, BuyNo<SellNo AND TickType='T' AND Price*Volume>=1000000)
FROM share.ngts_tick
PREWHERE TradeDate = toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s AND BuyNo>0 AND SellNo>0
GROUP BY SecurityID
"""

SZ_TICK_SQL = """
SELECT SecurityID,
 sumIf(TradePrice*TradeVolume, BuyNo>SellNo AND ExecType='1'),
 sumIf(TradePrice*TradeVolume, BuyNo<SellNo AND ExecType='1'),
 sumIf(TradePrice*TradeVolume, BuyNo>SellNo AND ExecType='1' AND TradePrice*TradeVolume>=1000000),
 sumIf(TradePrice*TradeVolume, BuyNo<SellNo AND ExecType='1' AND TradePrice*TradeVolume>=1000000)
FROM share.trans
PREWHERE TradeDate = toDate(%(trade_date)s)
WHERE SecurityID IN %(codes)s
GROUP BY SecurityID
"""


def fetch_tick_day(
    client, codes: Sequence[str], trade_date: str,
    limits: QueryLimits = QueryLimits(), sleep_fn=time.sleep,
) -> Dict[str,dict]:
    out={}
    for market_codes,sql in (
        ([bare_code(c) for c in codes if bare_code(c).startswith("6")],SH_TICK_SQL),
        ([bare_code(c) for c in codes if bare_code(c).startswith(("0","3"))],SZ_TICK_SQL),
    ):
        for batch in chunks(market_codes,limits.heavy_batch_size):
            rows=_execute_batch(client,sql,{"trade_date":trade_date,"codes":tuple(batch)},
                                len(batch),limits.heavy_batch_size,limits)
            for security_id,buy,sell,big_buy,big_sell in rows:
                out[bare_code(security_id)]={"active_buy":float(buy or 0),"active_sell":float(sell or 0),
                    "big_active_buy":float(big_buy or 0),"big_active_sell":float(big_sell or 0)}
            _pause(limits,sleep_fn)
    return out


def fetch_daily_market(trade_date: str) -> Dict[str,dict]:
    """一次日线+一次每日指标调用，不逐股访问。"""
    from core.tushare_proxy import get_proxy
    proxy=get_proxy(); compact=trade_date.replace("-","")
    daily=proxy.daily(trade_date=compact,fields="ts_code,close,pct_chg,amount")
    basic=proxy.daily_basic(trade_date=compact,fields="ts_code,turnover_rate")
    out={}
    if daily is not None and not daily.empty:
        for row in daily.to_dict("records"):
            out[bare_code(row.get("ts_code"))]={"close":row.get("close"),"pct_chg":row.get("pct_chg"),"amount":row.get("amount")}
    if basic is not None and not basic.empty:
        for row in basic.to_dict("records"):
            out.setdefault(bare_code(row.get("ts_code")),{})["turnover_rate"]=row.get("turnover_rate")
    return out


def merge_market_data(flow_rows: Iterable[Mapping], market: Mapping[str,Mapping], tick: Optional[Mapping[str,Mapping]]=None):
    tick=tick or {}; out=[]
    for source in flow_rows:
        row=dict(source); raw_missing=row.get("missing_fields") or []
        if isinstance(raw_missing,str):
            try: raw_missing=json.loads(raw_missing)
            except (ValueError,TypeError): raw_missing=[raw_missing]
        missing=set(raw_missing)
        for key in ("close","pct_chg","amount","turnover_rate"):
            value=market.get(row["code"],{}).get(key)
            row[key]=value
            if value is None: missing.add(key)
            else: missing.discard(key)
        for key in ("active_buy","active_sell","big_active_buy","big_active_sell"):
            if row["code"] in tick:
                row[key]=tick[row["code"]].get(key)
            else:
                # Incremental enrichment must not erase tick evidence written
                # by an earlier pass for another batch.
                row[key]=source.get(key)
        row["missing_fields"]=sorted(missing)
        out.append(row)
    return out
