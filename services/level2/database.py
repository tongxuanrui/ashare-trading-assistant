# -*- coding: utf-8 -*-
"""Legacy Level2Database facade backed exclusively by PostgreSQL."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Dict, List

from psycopg2.extras import execute_values

from core.l2_pg import connection, fetchall_dict


class Level2Database:
    def __init__(self, db_path=None):
        # db_path is retained only for source compatibility.
        self._init_tables()

    @contextmanager
    def _get_connection(self):
        with connection() as conn:
            yield conn

    def _init_tables(self):
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS l2_fund_flow_minute(
                      code text NOT NULL,trade_date date NOT NULL,minute text NOT NULL,
                      buy_volume bigint DEFAULT 0,buy_amount double precision DEFAULT 0,
                      buy_orders bigint DEFAULT 0,big_buy_volume bigint DEFAULT 0,
                      big_buy_amount double precision DEFAULT 0,big_buy_orders bigint DEFAULT 0,
                      sell_volume bigint DEFAULT 0,sell_amount double precision DEFAULT 0,
                      sell_orders bigint DEFAULT 0,big_sell_volume bigint DEFAULT 0,
                      big_sell_amount double precision DEFAULT 0,big_sell_orders bigint DEFAULT 0,
                      updated_at timestamptz DEFAULT now(),
                      PRIMARY KEY(code,trade_date,minute)
                    )
                    """
                )

    def save_transaction(self, data: Dict) -> bool:
        return self.save_transactions_batch([data]) == 1

    def save_transactions_batch(self, data_list: List[Dict]) -> int:
        rows = [
            (
                item["code"].split(".")[0], item["trade_date"], item["trade_time"],
                item.get("price"), item.get("volume"), item.get("amount"),
                item.get("bs_flag") or item.get("bs"), item.get("exec_type"),
                item.get("buy_no"), item.get("sell_no"), item.get("sub_seq"),
            )
            for item in data_list
        ]
        with connection() as conn:
            with conn.cursor() as cur:
                execute_values(
                    cur,
                    """
                    INSERT INTO l2_trans
                    (code,trade_date,trade_time,trade_price,trade_volume,trade_amount,
                     bs_flag,exec_type,buy_no,sell_no,sub_seq) VALUES %s
                    """,
                    rows,
                )
        return len(rows)

    def save_order(self, data: Dict) -> bool:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO l2_order
                    (code,trade_date,order_time,order_price,order_volume,
                     order_type,bs_flag,channel,seq_no)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        data["code"].split(".")[0], data["trade_date"],
                        data.get("order_time") or data.get("trade_time"),
                        data.get("price"), data.get("volume"), data.get("order_type"),
                        data.get("bs_flag") or data.get("side") or data.get("bs"),
                        data.get("channel"), data.get("seq_no") or data.get("seq"),
                    ),
                )
        return True

    def upsert_fund_flow_minute(self, data: Dict) -> bool:
        columns = (
            "code","trade_date","minute","buy_volume","buy_amount","buy_orders",
            "big_buy_volume","big_buy_amount","big_buy_orders","sell_volume",
            "sell_amount","sell_orders","big_sell_volume","big_sell_amount",
            "big_sell_orders",
        )
        values = tuple(data.get(column, 0) for column in columns)
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO l2_fund_flow_minute({','.join(columns)})
                    VALUES({','.join(['%s']*len(columns))})
                    ON CONFLICT(code,trade_date,minute) DO UPDATE SET
                    buy_volume=excluded.buy_volume,buy_amount=excluded.buy_amount,
                    buy_orders=excluded.buy_orders,big_buy_volume=excluded.big_buy_volume,
                    big_buy_amount=excluded.big_buy_amount,
                    big_buy_orders=excluded.big_buy_orders,
                    sell_volume=excluded.sell_volume,sell_amount=excluded.sell_amount,
                    sell_orders=excluded.sell_orders,
                    big_sell_volume=excluded.big_sell_volume,
                    big_sell_amount=excluded.big_sell_amount,
                    big_sell_orders=excluded.big_sell_orders,updated_at=now()
                    """,
                    values,
                )
        return True

    def get_fund_flow(self, code, trade_date, start_minute=None, end_minute=None):
        clauses = ["code=%s", "trade_date=%s"]
        params = [code.split(".")[0], trade_date]
        if start_minute:
            clauses.append("minute>=%s"); params.append(start_minute)
        if end_minute:
            clauses.append("minute<=%s"); params.append(end_minute)
        return fetchall_dict(
            "SELECT * FROM l2_fund_flow_minute WHERE "
            + " AND ".join(clauses) + " ORDER BY minute",
            tuple(params),
        )

    def get_daily_fund_flow(self, code, start_date, end_date):
        return fetchall_dict(
            """
            SELECT trade_date,SUM(buy_amount) buy_amount,SUM(sell_amount) sell_amount
            FROM l2_fund_flow_minute
            WHERE code=%s AND trade_date BETWEEN %s AND %s
            GROUP BY trade_date ORDER BY trade_date
            """,
            (code.split(".")[0], start_date, end_date),
        )

    def get_big_orders(self, code, trade_date, min_amount=500000):
        return fetchall_dict(
            """
            SELECT * FROM l2_order WHERE code=%s AND trade_date=%s
              AND order_price*order_volume>=%s ORDER BY created_at
            """,
            (code.split(".")[0], trade_date, min_amount),
        )

    def log_import_start(self, *args, **kwargs):
        return 0

    def log_import_complete(self, *args, **kwargs):
        return None
