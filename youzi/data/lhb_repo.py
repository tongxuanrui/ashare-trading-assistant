# -*- coding: utf-8 -*-
"""龙虎榜席位库 —— 落库每日席位明细并打游资标签，跟踪游资动向。"""
from youzi.db import get_conn
from youzi.config import seat_tag


def save_lhb(trade_date: str, records: list):
    """落库某日龙虎榜席位。records 来自 sources.get_lhb()，自动打游资标签。"""
    if not records:
        return 0
    conn = get_conn()
    n = 0
    for r in records:
        tag = seat_tag(r.get('seat_name', ''))
        conn.execute("""
            INSERT OR REPLACE INTO lhb_seats
            (trade_date, code, name, seat_name, seat_tag, buy_amount, sell_amount, net_amount)
            VALUES (?,?,?,?,?,?,?,?)
        """, (trade_date, r['code'], r.get('name'), r.get('seat_name'), tag,
              r.get('buy', 0), r.get('sell', 0), r.get('net', 0)))
        n += 1
    conn.commit(); conn.close()
    return n


def youzi_active(trade_date: str, exclude_tags=('机构', '北向', '其他')):
    """某日"游资席位"净买入的票（剔除机构/北向/无名席位）。
    返回 [{code, name, seat_tag, net_amount}]，按净买入降序。"""
    conn = get_conn()
    qs = ",".join("?" * len(exclude_tags))
    rows = conn.execute(f"""
        SELECT code, name, seat_tag, SUM(net_amount) net
        FROM lhb_seats
        WHERE trade_date=? AND seat_tag NOT IN ({qs})
        GROUP BY code, seat_tag
        HAVING net > 0
        ORDER BY net DESC
    """, (trade_date, *exclude_tags)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def seat_track(seat_tag_kw: str, days: int = 30):
    """跟踪某个游资标签近 N 天上过哪些票（看它的活跃度/偏好）。"""
    conn = get_conn()
    rows = conn.execute("""
        SELECT trade_date, code, name, net_amount
        FROM lhb_seats WHERE seat_tag=?
        ORDER BY trade_date DESC LIMIT ?
    """, (seat_tag_kw, days * 5)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
