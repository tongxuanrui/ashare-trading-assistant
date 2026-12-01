# -*- coding: utf-8 -*-
"""
战法引擎 v2 —— 基于训练段(2025-06-03~2025-12-31)探索结果重定义，
在验证段(2026-01-01~2026-06-11)做一次性样本外检验。

训练段结论（backtest/explore_train.py）：
  - P1 板后次日开盘追入：全分桶负期望（溢价全部兑现在隔夜）→ 整类砍掉
  - P2 昨弱今竞价：唯一正期望桶 = 大高开>7%（+0.63%/笔，55%胜率，n=1226）
v2 只保留一个战法：W2S-X 弱转强·强确认版。
预注册参数（2026-06-11 定，验证段跑前不改）：
  gap > 7.0；pull > -1.0（9:20后无塌价）；昨弱=炸板∪烂板(开板≥2/衰减>50%/尾盘回封)
"""
import json
from youzi.db import get_conn
from youzi.data import ashare
from youzi.tactics.engine import _stage_of

P = {'gap_min': 7.0, 'pull_min': -1.0, 'max_board': 3}


def w2sx(conn, d_prev: str, d: str) -> list:
    weak = {}
    for r in conn.execute(
            "SELECT code,name FROM break_board_history WHERE trade_date=?", (d_prev,)):
        weak[r['code']] = {'name': r['name'], 'why': '炸板'}
    for r in conn.execute("""
            SELECT h.code, h.name, h.open_times, h.board_num, m.seal_decay, m.late_reseal
            FROM limit_up_history h LEFT JOIN board_micro m
              ON m.trade_date=h.trade_date AND m.code=h.code
            WHERE h.trade_date=?""", (d_prev,)):
        if (r['board_num'] or 1) > P['max_board']:
            continue
        if ((r['open_times'] or 0) >= 2 or (r['seal_decay'] or 0) > 0.5
                or (r['late_reseal'] or 0) == 1):
            weak[r['code']] = {'name': r['name'], 'why': '烂板'}
    if not weak:
        return []
    stage = _stage_of(conn, d_prev)
    out = []
    qmarks = ','.join('?' * len(weak))
    for a in conn.execute(
            f"""SELECT code, gap_pct, pull_pct, auc_ratio FROM auction_daily
                WHERE trade_date=? AND code IN ({qmarks})""", [d] + list(weak)):
        w = weak[a['code']]
        if not ashare.is_emotion_pool(a['code'], w['name'] or ''):
            continue
        if a['gap_pct'] is None or a['gap_pct'] <= P['gap_min']:
            continue
        if a['pull_pct'] is not None and a['pull_pct'] < P['pull_min']:
            continue
        out.append({'tactic': 'w2sx', 'signal_date': d, 'entry_date': d,
                    'code': a['code'], 'name': w['name'], 'stage': stage,
                    'score': float(a['gap_pct']),
                    'meta': json.dumps({'why': w['why'], 'gap': a['gap_pct'],
                                        'pull': a['pull_pct'], 'ar': a['auc_ratio']},
                                       ensure_ascii=False)})
    out.sort(key=lambda x: -x['score'])
    return out


def generate_all(start: str, end: str) -> list:
    conn = get_conn()
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (start, end))]
    signals = []
    for i, d in enumerate(days):
        if i > 0:
            signals += w2sx(conn, days[i - 1], d)
    conn.close()
    signals.sort(key=lambda x: (x['entry_date'], -x['score']))
    return signals
