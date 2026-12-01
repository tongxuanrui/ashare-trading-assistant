# -*- coding: utf-8 -*-
"""Backfill L2 orders from ClickHouse into PostgreSQL/TimescaleDB."""
from __future__ import annotations

import os
from datetime import date

import clickhouse_connect
from psycopg2.extras import execute_values

from core.l2_pg import connection, fetchall, fetchone
from core.mqtt_config import get_subscription_snapshot
from core.l2_query import ch_security_id


def _ch():
    password = os.getenv("CLICKHOUSE_PASSWORD") or os.getenv("CLICKHOUSE_PWD")
    if not password:
        # Compatibility with the existing centrally used CH configuration.
        from core.l2_data_service import CH_PASS
        password = CH_PASS
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "localhost"),
        port=int(os.getenv("CLICKHOUSE_PORT", "8123")),
        username=os.getenv("CLICKHOUSE_USER", "hisdata127"),
        password=password,
        database=os.getenv("CLICKHOUSE_DB", "share"),
    )


def backfill_date(date_str: str | None = None, codes=None) -> int:
    """Insert missing CH order events into PG without duplicating existing rows."""
    date_str = date_str or date.today().isoformat()
    codes = list(codes or get_subscription_snapshot().stocks)
    ch = _ch()
    total = 0
    try:
        for code in codes:
            sid = ch_security_id(code)
            result = ch.query(
                """
                SELECT OrderTime,Price,Volume,Side,OrderType
                FROM `order`
                WHERE SecurityID=%(sid)s AND TradeDate=%(trade_date)s
                ORDER BY OrderTime
                """,
                parameters={"sid": sid, "trade_date": date_str},
            )
            if not result.result_rows:
                continue
            existing = {
                (str(row[0]), float(row[1]), int(row[2]), str(row[3]), str(row[4]))
                for row in fetchall(
                    """
                    SELECT order_time,order_price,order_volume,order_type,bs_flag
                    FROM l2_order WHERE code=%s AND trade_date=%s
                    """,
                    (code, date_str),
                )
            }
            rows = []
            for event in result.result_rows:
                order_time = str(event[0])[-12:]
                price = float(event[1] or 0)
                volume = int(event[2] or 0)
                bs_flag = "B" if str(event[3]) in {"1", "B"} else "S"
                order_type = str(event[4] or "")
                signature = (order_time, price, volume, order_type, bs_flag)
                if price <= 0 or volume <= 0 or signature in existing:
                    continue
                existing.add(signature)
                rows.append(
                    (code, date_str, order_time, price, volume, order_type, bs_flag)
                )
            if rows:
                with connection() as conn:
                    previous = conn.autocommit
                    conn.autocommit = False
                    try:
                        with conn.cursor() as cur:
                            execute_values(
                                cur,
                                """
                                INSERT INTO l2_order
                                (code,trade_date,order_time,order_price,
                                 order_volume,order_type,bs_flag)
                                VALUES %s
                                """,
                                rows,
                                page_size=5000,
                            )
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        raise
                    finally:
                        conn.autocommit = previous
                total += len(rows)
    finally:
        ch.close()
    return total


def backfill_trans_date(date_str: str | None = None, codes=None) -> int:
    """Insert missing CH transaction events into PG."""
    date_str = date_str or date.today().isoformat()
    codes = list(codes or get_subscription_snapshot().stocks)
    ch = _ch()
    total = 0
    try:
        for code in codes:
            if code.startswith("6"):
                table = "ngts_tick"
                time_col, price_col, volume_col = "TickTime", "Price", "Volume"
                event_filter = "TickType='T'"
            else:
                table = "trans"
                time_col, price_col, volume_col = (
                    "TradeTime", "TradePrice", "TradeVolume"
                )
                event_filter = "ExecType='1'"
            result = ch.query(
                f"""
                SELECT {time_col},{price_col},{volume_col},BuyNo,SellNo
                FROM {table}
                PREWHERE TradeDate=toDate(%(trade_date)s)
                WHERE SecurityID=%(code)s
                  AND {event_filter}
                  AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo
                  AND {price_col}>0 AND {volume_col}>0
                ORDER BY {time_col}
                """,
                parameters={"code": code, "trade_date": date_str},
            )
            if not result.result_rows:
                continue
            existing = {
                (str(row[0]), float(row[1]), int(row[2]), row[3], row[4])
                for row in fetchall(
                    """
                    SELECT trade_time,trade_price,trade_volume,buy_no,sell_no
                    FROM l2_trans WHERE code=%s AND trade_date=%s
                    """,
                    (code, date_str),
                )
            }
            rows = []
            for event in result.result_rows:
                event_time = str(event[0])[-12:]
                price = float(event[1])
                volume = int(event[2])
                buy_no = int(event[3]) if event[3] is not None else None
                sell_no = int(event[4]) if event[4] is not None else None
                signature = (event_time, price, volume, buy_no, sell_no)
                if signature in existing:
                    continue
                existing.add(signature)
                bs_flag = (
                    "B" if buy_no is not None and sell_no is not None and buy_no > sell_no
                    else "S" if buy_no is not None and sell_no is not None and buy_no < sell_no
                    else ""
                )
                rows.append(
                    (
                        code, date_str, event_time, price, volume, price*volume,
                        bs_flag, "CH_BACKFILL", buy_no, sell_no,
                    )
                )
            if rows:
                with connection() as conn:
                    previous = conn.autocommit
                    conn.autocommit = False
                    try:
                        with conn.cursor() as cur:
                            execute_values(
                                cur,
                                """
                                INSERT INTO l2_trans
                                (code,trade_date,trade_time,trade_price,trade_volume,
                                 trade_amount,bs_flag,exec_type,buy_no,sell_no)
                                VALUES %s
                                """,
                                rows,
                                page_size=5000,
                            )
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        raise
                    finally:
                        conn.autocommit = previous
                total += len(rows)
    finally:
        ch.close()
    return total


if __name__ == "__main__":
    print("inserted", backfill_date())
