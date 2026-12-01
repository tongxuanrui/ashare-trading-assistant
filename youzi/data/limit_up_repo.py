# -*- coding: utf-8 -*-
"""涨停板历史库 —— 落库每日涨停 + 回填次日表现，供溢价模型用。"""
from youzi.db import get_conn


def save_limit_ups(trade_date: str, records: list):
    """落库某日全部涨停。records 来自 sources.get_limit_up_list()。"""
    if not records:
        return 0
    conn = get_conn()
    n = 0
    for r in records:
        conn.execute("""
            INSERT OR REPLACE INTO limit_up_history
            (trade_date, code, name, board_num, seal_amount, first_time,
             open_times, theme, pct_chg)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (trade_date, r['code'], r.get('name'), r.get('board_num', 1),
              r.get('seal_amount', 0), r.get('first_time'), r.get('open_times', 0),
              r.get('theme', ''), r.get('pct_chg', 0)))
        n += 1
    conn.commit(); conn.close()
    return n


def backfill_next_day(trade_date: str, next_pct: dict, next_limit_codes: set):
    """回填 trade_date 那批涨停的"次日表现"。
    next_pct: {code: 次日收盘涨幅%}；next_limit_codes: 次日仍涨停的 code 集合。"""
    conn = get_conn()
    rows = conn.execute("SELECT code FROM limit_up_history WHERE trade_date=?",
                        (trade_date,)).fetchall()
    n = 0
    for (code,) in [(r['code'],) for r in rows]:
        close = next_pct.get(code)
        promoted = 1 if code in next_limit_codes else 0
        conn.execute("""UPDATE limit_up_history
                        SET next_day_close=?, promoted=? WHERE trade_date=? AND code=?""",
                     (close, promoted, trade_date, code))
        n += 1
    conn.commit(); conn.close()
    return n


def get_ups_by_date(date: str):
    """取某日全部涨停（不要求已回填 promoted）。供情绪/龙头用。
    修复：query_history 带 'promoted IS NOT NULL' 过滤，会把当天刚存、还没回填的
    涨停全过滤掉 → 同日龙头恒为空、缓存失效。本函数不带该过滤。"""
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM limit_up_history WHERE trade_date=? ORDER BY board_num DESC",
        (date,)).fetchall()]
    conn.close()
    return rows


def query_history(board_num: int = None, theme: str = None, limit: int = 500):
    """按条件取历史涨停（带次日表现），供统计模型 —— 仅取已回填(promoted)的样本。"""
    sql = "SELECT * FROM limit_up_history WHERE promoted IS NOT NULL"
    args = []
    if board_num is not None:
        sql += " AND board_num=?"; args.append(board_num)
    if theme:
        sql += " AND theme=?"; args.append(theme)
    sql += " ORDER BY trade_date DESC LIMIT ?"; args.append(limit)
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    conn.close()
    return rows
