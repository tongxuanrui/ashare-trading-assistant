# -*- coding: utf-8 -*-
"""
影子交易日志 —— 影子模式核心：只记录"会怎么做"，绝不实盘。

跑够样本后，用这里的统计验证"游资框架"到底有没有效，再谈灰度接入。
"""
from youzi.db import get_conn


def log_signal(trade_date, code, name, action, reason, emotion_stage,
               leader_rank=None, entry_price=None):
    """记录一条影子信号。"""
    conn = get_conn()
    conn.execute("""
        INSERT INTO shadow_signals
        (trade_date, code, name, action, reason, emotion_stage, leader_rank, entry_price)
        VALUES (?,?,?,?,?,?,?,?)
    """, (trade_date, code, name, action, reason, emotion_stage, leader_rank, entry_price))
    conn.commit(); conn.close()


def backfill_returns(trade_date, next_pct: dict):
    """回填某日影子信号的次日收益。next_pct: {code: 次日涨幅%}。"""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, code, action FROM shadow_signals WHERE trade_date=?",
        (trade_date,)).fetchall()
    for r in rows:
        ret = next_pct.get(r['code'])
        if ret is None:
            continue
        # avoid/hold 不计盈亏；只评估 relay_buy/low_suck
        hit = 1 if ret > 0 else 0
        conn.execute("UPDATE shadow_signals SET next_day_return=?, hit=? WHERE id=?",
                     (ret, hit, r['id']))
    conn.commit(); conn.close()


def stats(days: int = 60) -> dict:
    """影子战绩统计（只看真正给了买入动作的信号）。"""
    conn = get_conn()
    rows = conn.execute("""
        SELECT action, next_day_return, hit FROM shadow_signals
        WHERE action IN ('relay_buy','low_suck') AND next_day_return IS NOT NULL
        ORDER BY trade_date DESC LIMIT ?
    """, (days * 20,)).fetchall()
    conn.close()
    n = len(rows)
    if n == 0:
        return {'n': 0, 'note': '暂无已回填的买入信号'}
    wins = sum(1 for r in rows if r['hit'] == 1)
    avg = sum(r['next_day_return'] for r in rows) / n
    # 也统计"避开"的有效性可另做；此处先看进攻信号
    return {
        'n': n, 'win_rate': round(wins / n, 3),
        'avg_next_day_return': round(avg, 2),
        'note': f"近{n}条买入信号：胜率{wins/n:.0%}，次日均收益{avg:+.2f}%",
    }
