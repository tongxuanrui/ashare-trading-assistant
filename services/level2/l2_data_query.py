# -*- coding: utf-8 -*-
"""Level-2 analysis query interface backed by PostgreSQL/TimescaleDB."""
from datetime import date
from typing import Dict, List, Optional

from core.l2_pg import fetchall_dict, fetchone


class L2DataQuery:
    def __init__(self, db_path: str = None):
        # db_path remains accepted for call-site compatibility.
        self.db_path = db_path

    def get_latest_trans(self, code: str, limit: int = 100) -> List[Dict]:
        return fetchall_dict(
            """
            SELECT * FROM l2_trans
            WHERE code=%s AND trade_date=%s AND bs_flag IN ('B','S')
            ORDER BY trade_time DESC
            LIMIT %s
            """,
            (code.split(".", 1)[0], date.today(), int(limit)),
        )

    def get_today_flow(self, code: str) -> Dict:
        bare = code.split(".", 1)[0]
        row = fetchone(
            """
            SELECT
                COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B'),0),
                COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S'),0),
                COALESCE(sum(trade_volume),0),
                count(*),
                COALESCE(avg(trade_price),0)
            FROM l2_trans
            WHERE code=%s AND trade_date=CURRENT_DATE
              AND bs_flag IN ('B','S')
            """,
            (bare,),
        )
        buy, sell, volume, count, avg_price = row
        return {
            "code": bare,
            "buy_amount": round(buy, 2),
            "sell_amount": round(sell, 2),
            "net_flow": round(buy - sell, 2),
            "total_volume": volume,
            "trade_count": count,
            "avg_price": round(avg_price, 2),
            "flow_ratio": round((buy - sell) / (buy + sell) * 100, 2)
            if buy + sell
            else 0,
        }

    def get_multi_stock_flow(self, codes: List[str]) -> Dict[str, Dict]:
        return {code: self.get_today_flow(code) for code in codes}

    def get_big_orders(
        self, code: str, min_amount: float = 100000
    ) -> List[Dict]:
        return fetchall_dict(
            """
            SELECT * FROM l2_trans
            WHERE code=%s AND trade_date=CURRENT_DATE
              AND bs_flag IN ('B','S') AND trade_amount >= %s
            ORDER BY trade_time DESC
            LIMIT 50
            """,
            (code.split(".", 1)[0], min_amount),
        )

    def get_realtime_quote(self, code: str) -> Optional[Dict]:
        bare = code.split(".", 1)[0]
        row = fetchone(
            """
            SELECT
                (array_agg(trade_price ORDER BY trade_time DESC))[1],
                max(trade_time),
                min(trade_price),
                max(trade_price),
                COALESCE(sum(trade_volume),0),
                COALESCE(sum(trade_amount),0)
            FROM l2_trans
            WHERE code=%s AND trade_date=CURRENT_DATE
              AND bs_flag IN ('B','S')
            """,
            (bare,),
        )
        if not row or row[0] is None:
            return None
        return {
            "code": bare,
            "price": row[0],
            "time": row[1],
            "low": row[2],
            "high": row[3],
            "volume": row[4],
            "amount": row[5],
        }


def get_l2_flow(code: str) -> Dict:
    return L2DataQuery().get_today_flow(code)


def get_l2_flow_batch(codes: List[str]) -> Dict[str, Dict]:
    return L2DataQuery().get_multi_stock_flow(codes)
