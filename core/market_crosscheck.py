"""Cross-source validation for completed market data.

ClickHouse is authoritative for historical L2 transactions.  Tushare is used
for official daily turnover, index bars and the trade calendar.  The module
checks alignment; it never blends incompatible money-flow definitions.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Mapping, Sequence

from core.ch_query_gateway import QueryPolicy, create_readonly_client
from core.l2_pg import connection, fetchall_dict, fetchone_dict
from core.tushare_proxy import get_proxy

INDEX_CODES = ("000001.SH", "399001.SZ", "399006.SZ")
AMOUNT_TOLERANCE = 0.02


def ensure_schema() -> None:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS market_index_daily(
                 trade_date date NOT NULL,ts_code text NOT NULL,
                 close double precision NOT NULL,pre_close double precision,
                 pct_chg double precision,volume double precision,amount double precision,
                 source_type text NOT NULL DEFAULT 'Tushare',updated_at timestamptz NOT NULL DEFAULT now(),
                 PRIMARY KEY(trade_date,ts_code))"""
        )
        cur.execute(
            """CREATE INDEX IF NOT EXISTS idx_market_index_daily_code_date
               ON market_index_daily(ts_code,trade_date DESC)"""
        )
        cur.execute(
            """CREATE TABLE IF NOT EXISTS market_source_crosscheck(
                 trade_date date PRIMARY KEY,status text NOT NULL,
                 tushare_trade_date date,ch_trans_trade_date date,ch_tick_trade_date date,
                 pg_feature_trade_date date,compared_count integer NOT NULL DEFAULT 0,
                 amount_match_ratio double precision,median_amount_deviation double precision,
                 max_amount_deviation double precision,details jsonb NOT NULL DEFAULT '{}'::jsonb,
                 checked_at timestamptz NOT NULL DEFAULT now())"""
        )


def amount_consistency(
    feature_rows: Sequence[Mapping], daily_by_code: Mapping[str, Mapping],
    tolerance: float = AMOUNT_TOLERANCE,
) -> dict:
    deviations = []
    missing = []
    for row in feature_rows:
        code = str(row["code"])[:6]
        daily = daily_by_code.get(code)
        official = float((daily or {}).get("amount") or 0) * 1000.0
        actual = float(row.get("total_turnover") or 0)
        if official <= 0:
            missing.append(code)
            continue
        deviations.append(abs(actual - official) / official)
    passed = sum(value <= tolerance for value in deviations)
    return {
        "compared_count": len(deviations),
        "missing_count": len(missing),
        "missing_codes": missing[:50],
        "amount_match_ratio": passed / len(deviations) if deviations else 0.0,
        "median_amount_deviation": median(deviations) if deviations else None,
        "max_amount_deviation": max(deviations) if deviations else None,
    }


def latest_clickhouse_dates() -> dict:
    client = create_readonly_client(QueryPolicy(max_execution_time=30, max_result_rows=10))
    try:
        trans = client.execute(
            "SELECT max(TradeDate) FROM share.trans WHERE TradeDate>=today()-7"
        )[0][0]
        tick = client.execute(
            "SELECT max(TradeDate) FROM share.ngts_tick WHERE TradeDate>=today()-7"
        )[0][0]
        return {"trans": trans, "ngts_tick": tick}
    finally:
        client.disconnect()


def sync_indices(pro=None, days: int = 90) -> int:
    ensure_schema()
    pro = pro or get_proxy()
    end = date.today().strftime("%Y%m%d")
    start = (date.today() - timedelta(days=max(120, days * 2))).strftime("%Y%m%d")
    rows = []
    for code in INDEX_CODES:
        frame = pro.index_daily(
            ts_code=code, start_date=start, end_date=end,
            fields="ts_code,trade_date,close,pre_close,pct_chg,vol,amount",
        )
        if frame is None or frame.empty:
            continue
        for _, item in frame.head(days).iterrows():
            rows.append((
                datetime.strptime(str(item.trade_date), "%Y%m%d").date(), code,
                float(item.close), float(item.pre_close or 0), float(item.pct_chg or 0),
                float(item.vol or 0), float(item.amount or 0),
            ))
    with connection() as conn, conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO market_index_daily(
                 trade_date,ts_code,close,pre_close,pct_chg,volume,amount)
               VALUES(%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT(trade_date,ts_code) DO UPDATE SET
                 close=EXCLUDED.close,pre_close=EXCLUDED.pre_close,
                 pct_chg=EXCLUDED.pct_chg,volume=EXCLUDED.volume,
                 amount=EXCLUDED.amount,updated_at=now()""", rows,
        )
    return len(rows)


def run_crosscheck(pro=None) -> dict:
    ensure_schema()
    pro = pro or get_proxy()
    ch_dates = latest_clickhouse_dates()
    feature = fetchone_dict(
        """SELECT max(trade_date) trade_date FROM l2_feature_runs
           WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
             AND status='ready' AND complete_ratio>=0.96"""
    )
    feature_date = feature.get("trade_date") if feature else None
    daily = pro.daily(
        trade_date=feature_date.strftime("%Y%m%d") if feature_date else date.today().strftime("%Y%m%d"),
        fields="ts_code,trade_date,close,pre_close,pct_chg,amount",
    )
    ts_date = None
    daily_by_code = {}
    if daily is not None and not daily.empty:
        ts_date = datetime.strptime(str(daily.iloc[0].trade_date), "%Y%m%d").date()
        daily_by_code = {
            str(item.ts_code).split(".")[0]: item.to_dict()
            for _, item in daily.iterrows()
        }
    features = fetchall_dict(
        """SELECT DISTINCT ON (code) code,total_turnover
           FROM stock_l2_daily_features
           WHERE trade_date=%s AND source_type='ClickHouse'
             AND completeness_status='COMPLETE'
           ORDER BY code,is_official DESC,calculated_at DESC""", (feature_date,)
    ) if feature_date else []
    consistency = amount_consistency(features, daily_by_code)
    dates_aligned = bool(
        feature_date and ts_date == feature_date
        and ch_dates["trans"] >= feature_date and ch_dates["ngts_tick"] >= feature_date
    )
    upstream_ahead = bool(
        feature_date and (
            ch_dates["trans"] > feature_date or ch_dates["ngts_tick"] > feature_date
        )
    )
    status = (
        "PENDING_FEATURES" if upstream_ahead
        else "PASSED" if dates_aligned and consistency["compared_count"] >= 20
        and consistency["amount_match_ratio"] >= .98
        else "FAILED"
    )
    result = {
        "trade_date": feature_date, "status": status,
        "tushare_trade_date": ts_date, "ch_trans_trade_date": ch_dates["trans"],
        "ch_tick_trade_date": ch_dates["ngts_tick"],
        "pg_feature_trade_date": feature_date, **consistency,
        "note": "CH L2 turnover vs Tushare official amount; flow definitions are not mixed",
    }
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO market_source_crosscheck(
                 trade_date,status,tushare_trade_date,ch_trans_trade_date,
                 ch_tick_trade_date,pg_feature_trade_date,compared_count,
                 amount_match_ratio,median_amount_deviation,max_amount_deviation,details)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
               ON CONFLICT(trade_date) DO UPDATE SET status=EXCLUDED.status,
                 tushare_trade_date=EXCLUDED.tushare_trade_date,
                 ch_trans_trade_date=EXCLUDED.ch_trans_trade_date,
                 ch_tick_trade_date=EXCLUDED.ch_tick_trade_date,
                 pg_feature_trade_date=EXCLUDED.pg_feature_trade_date,
                 compared_count=EXCLUDED.compared_count,
                 amount_match_ratio=EXCLUDED.amount_match_ratio,
                 median_amount_deviation=EXCLUDED.median_amount_deviation,
                 max_amount_deviation=EXCLUDED.max_amount_deviation,
                 details=EXCLUDED.details,checked_at=now()""",
            (feature_date,status,ts_date,ch_dates["trans"],ch_dates["ngts_tick"],
             feature_date,consistency["compared_count"],consistency["amount_match_ratio"],
             consistency["median_amount_deviation"],consistency["max_amount_deviation"],
             json.dumps(result,ensure_ascii=False,default=str)),
        )
    result["index_rows_upserted"] = sync_indices(pro)
    return result
