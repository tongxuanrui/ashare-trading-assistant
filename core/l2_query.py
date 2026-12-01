# -*- coding: utf-8 -*-
"""Canonical L2 queries against local PostgreSQL/TimescaleDB."""
from datetime import date

from core.l2_pg import fetchone


def _strip(code: str) -> str:
    value = str(code or "").strip().upper()
    for suffix in (".XSHG", ".XSHE", ".SH", ".SZ"):
        value = value.replace(suffix, "")
    return value


def ch_security_id(code: str) -> str:
    """Both CH ``ngts_tick`` and ``trans`` use bare six-digit IDs."""
    value = _strip(code)
    if len(value) != 6 or not value.isdigit():
        raise ValueError(f"invalid SecurityID: {code!r}")
    return value


def get_l2_trans(code: str, trade_date: str = None, db_path: str = None):
    """Return today's (or one specified day's) transaction B/S summary."""
    target_date = trade_date or date.today().isoformat()
    row = fetchone(
        """
        SELECT count(*),
               count(*) FILTER (WHERE bs_flag='B'),
               count(*) FILTER (WHERE bs_flag='S'),
               COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B'),0),
               COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S'),0),
               COALESCE(sum(trade_amount) FILTER
                 (WHERE bs_flag='B' AND trade_amount<100000),0),
               COALESCE(sum(trade_amount) FILTER
                 (WHERE bs_flag='S' AND trade_amount<100000),0),
               COALESCE(sum(trade_amount) FILTER
                 (WHERE bs_flag='B' AND trade_amount>=100000
                  AND trade_amount<300000),0),
               COALESCE(sum(trade_amount) FILTER
                 (WHERE bs_flag='S' AND trade_amount>=100000
                  AND trade_amount<300000),0),
               COALESCE(sum(trade_amount) FILTER
                 (WHERE bs_flag='B' AND trade_amount>=300000),0),
               COALESCE(sum(trade_amount) FILTER
                 (WHERE bs_flag='S' AND trade_amount>=300000),0),
               min(trade_time),max(trade_time)
        FROM l2_trans
        WHERE code=%s AND trade_date=%s
        """,
        (_strip(code), target_date),
    )
    if row and row[0]:
        buy = float(row[3])
        sell = float(row[4])
        directional_count = int(row[1] or 0) + int(row[2] or 0)
        return {
            "count": row[0],
            "bs_ratio": buy / max(sell, 1),
            "buy_pct": int(row[1] or 0) / max(directional_count, 1),
            "buy_amount": buy,
            "sell_amount": sell,
            "retail_buy_amount": float(row[5]),
            "retail_sell_amount": float(row[6]),
            "medium_buy_amount": float(row[7]),
            "medium_sell_amount": float(row[8]),
            "big_buy_amount": float(row[9]),
            "big_sell_amount": float(row[10]),
            "big_buy_pct": float(row[9]) / max(float(row[9])+float(row[10]), 1),
            "window_scope": "full_session_cumulative",
            "first_trade_time": row[11],
            "last_trade_time": row[12],
        }
    return None


def get_l2_order(code: str, trade_date: str = None, db_path: str = None):
    """Return today's (or one specified day's) order B/S summary."""
    target_date = trade_date or date.today().isoformat()
    row = fetchone(
        """
        SELECT count(*),
               COALESCE(sum(order_volume) FILTER (WHERE bs_flag='B'),0),
               COALESCE(sum(order_volume) FILTER (WHERE bs_flag='S'),0)
        FROM l2_order
        WHERE code=%s AND trade_date=%s
        """,
        (_strip(code), target_date),
    )
    if row and row[0]:
        buy = float(row[1])
        sell = float(row[2])
        return {
            "count": row[0],
            "bs_ratio": buy / max(sell, 1),
            "buy_vol": buy,
            "sell_vol": sell,
        }
    return None


def has_l2_today(code: str, db_path: str = None) -> bool:
    row = fetchone(
        """
        SELECT EXISTS(
            SELECT 1 FROM l2_trans WHERE code=%s AND trade_date=CURRENT_DATE
        )
        """,
        (_strip(code),),
    )
    return bool(row and row[0])
