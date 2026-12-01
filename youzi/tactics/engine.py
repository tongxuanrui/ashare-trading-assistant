# -*- coding: utf-8 -*-
"""
战法引擎 —— 游资经典战法的可回测版。只产信号，不碰钱；钱的事归 backtest/。

参数一次定死（写死在 PARAMS，回测前不看结果调参，防过拟合——红线7的延伸）。
每条信号: {tactic, signal_date, entry_date, code, name, stage, score, meta}
entry/exit 价格与可行性(一字买不进/跌停卖不出)由回测器统一裁决。
"""
import json
import logging
from youzi.db import get_conn
from youzi.data import ashare

logger = logging.getLogger('youzi.tactics')

PARAMS = {
    'w2s': {                      # T1 竞价弱转强
        'gap_lo': 1.0,            # 竞价高开下限%
        'gap_hi': 7.0,            # 上限(再高接近一字没肉)
        'pull_min': -1.5,         # 9:20后塌价超过1.5%=诱多，否决
        'auc_ratio_min': 0.010,   # 竞价量/昨日总量 ≥1%（强承接）
        'max_board': 3,           # 纪律: 不接>3板
    },
    'first_board': {              # T2 首板次日接力
        'seal_before': '10:30:00',
        'max_open_cnt': 1,
        'max_decay': 0.30,
        'min_sweep': 2e7,         # 封板前60秒吃单≥2000万
        'min_seal_amt': 5e7,      # 封单峰值金额≥5000万
    },
    'leader_2b': {                # T3 龙头二板确认
        'boards': (2, 3),
        'min_theme_ups': 3,
        'max_decay': 0.50,
    },
}


def _stage_of(conn, date):
    r = conn.execute("SELECT stage FROM emotion_cycle_daily WHERE trade_date=?", (date,)).fetchone()
    return r[0] if r else '未知'


def _tradeable(code, name=''):
    return ashare.is_emotion_pool(code, name)


def t1_weak2strong(conn, d_prev: str, d: str) -> list:
    """昨弱(炸板/烂板) → 今竞价转强(高开+量足+无诱多) → 今日开盘买。"""
    P = PARAMS['w2s']
    weak = {}   # code -> 弱因
    for r in conn.execute("SELECT code,name,open_times FROM break_board_history WHERE trade_date=?", (d_prev,)):
        weak[r['code']] = {'name': r['name'], 'why': '炸板', 'board': 1}
    for r in conn.execute("""
            SELECT h.code, h.name, h.open_times, h.board_num,
                   m.seal_decay, m.late_reseal
            FROM limit_up_history h LEFT JOIN board_micro m
              ON m.trade_date = h.trade_date AND m.code = h.code
            WHERE h.trade_date=?""", (d_prev,)):
        is_weak = ((r['open_times'] or 0) >= 2
                   or (r['seal_decay'] is not None and r['seal_decay'] > 0.5)
                   or (r['late_reseal'] or 0) == 1)
        if is_weak and (r['board_num'] or 1) <= P['max_board']:
            weak[r['code']] = {'name': r['name'], 'why': '烂板', 'board': r['board_num']}
    if not weak:
        return []
    stage = _stage_of(conn, d_prev)
    out = []
    qmarks = ','.join('?' * len(weak))
    for a in conn.execute(
            f"""SELECT code, gap_pct, pull_pct, auc_ratio, open_px
                FROM auction_daily WHERE trade_date=? AND code IN ({qmarks})""",
            [d] + list(weak)):
        w = weak[a['code']]
        if not _tradeable(a['code'], w['name'] or ''):
            continue
        if a['gap_pct'] is None or not (P['gap_lo'] <= a['gap_pct'] <= P['gap_hi']):
            continue
        if a['pull_pct'] is not None and a['pull_pct'] < P['pull_min']:
            continue
        if a['auc_ratio'] is None or a['auc_ratio'] < P['auc_ratio_min']:
            continue
        out.append({
            'tactic': 'weak2strong', 'signal_date': d, 'entry_date': d,
            'code': a['code'], 'name': w['name'], 'stage': stage,
            'score': float(a['auc_ratio']),
            'meta': json.dumps({'why': w['why'], 'gap': a['gap_pct'],
                                'pull': a['pull_pct'], 'auc_ratio': a['auc_ratio']},
                               ensure_ascii=False),
        })
    out.sort(key=lambda x: x['score'], reverse=True)
    return out


def t2_first_board(conn, d: str, d_next: str) -> list:
    """今日高质量首板(显微镜过滤) → 次日开盘买。"""
    P = PARAMS['first_board']
    stage = _stage_of(conn, d)
    out = []
    for r in conn.execute("""
            SELECT h.code, h.name, h.board_num, m.first_seal, m.open_cnt, m.seal_decay,
                   m.sweep_amt_60s, m.max_seal_vol, m.limit_price, m.yiziban, m.closed_sealed
            FROM limit_up_history h JOIN board_micro m
              ON m.trade_date = h.trade_date AND m.code = h.code
            WHERE h.trade_date=? AND h.board_num=1""", (d,)):
        if not _tradeable(r['code'], r['name'] or ''):
            continue
        if not r['closed_sealed'] or r['yiziban']:
            continue
        if not r['first_seal'] or r['first_seal'] > P['seal_before']:
            continue
        if (r['open_cnt'] or 0) > P['max_open_cnt']:
            continue
        if r['seal_decay'] is None or r['seal_decay'] > P['max_decay']:
            continue
        if (r['sweep_amt_60s'] or 0) < P['min_sweep']:
            continue
        seal_amt = (r['max_seal_vol'] or 0) * (r['limit_price'] or 0)
        if seal_amt < P['min_seal_amt']:
            continue
        out.append({
            'tactic': 'first_board', 'signal_date': d, 'entry_date': d_next,
            'code': r['code'], 'name': r['name'], 'stage': stage,
            'score': seal_amt,
            'meta': json.dumps({'seal': r['first_seal'], 'decay': r['seal_decay'],
                                'sweep_wan': round((r['sweep_amt_60s'] or 0) / 1e4),
                                'seal_amt_wan': round(seal_amt / 1e4)}, ensure_ascii=False),
        })
    out.sort(key=lambda x: x['score'], reverse=True)
    return out


def t3_leader_2b(conn, d: str, d_next: str) -> list:
    """题材内涨停≥3只的龙一、2-3板 → 次日开盘买。"""
    P = PARAMS['leader_2b']
    stage = _stage_of(conn, d)
    rows = [dict(r) for r in conn.execute("""
        SELECT h.code, h.name, h.board_num, h.seal_amount, h.theme,
               m.seal_decay, m.yiziban, m.closed_sealed
        FROM limit_up_history h LEFT JOIN board_micro m
          ON m.trade_date = h.trade_date AND m.code = h.code
        WHERE h.trade_date=?""", (d,))]
    by_theme = {}
    for r in rows:
        by_theme.setdefault(r['theme'] or '其他', []).append(r)
    out = []
    for theme, lst in by_theme.items():
        if len(lst) < P['min_theme_ups'] or theme == '其他':
            continue
        lst.sort(key=lambda x: ((x['board_num'] or 1), (x['seal_amount'] or 0)), reverse=True)
        r = lst[0]   # 龙一
        if (r['board_num'] or 1) not in P['boards']:
            continue
        if not _tradeable(r['code'], r['name'] or ''):
            continue
        if r['yiziban']:
            continue
        if r['seal_decay'] is not None and r['seal_decay'] > P['max_decay']:
            continue
        out.append({
            'tactic': 'leader_2b', 'signal_date': d, 'entry_date': d_next,
            'code': r['code'], 'name': r['name'], 'stage': stage,
            'score': float(r['board_num'] or 1) * 1e9 + (r['seal_amount'] or 0),
            'meta': json.dumps({'theme': theme, 'board': r['board_num'],
                                'theme_ups': len(lst)}, ensure_ascii=False),
        })
    out.sort(key=lambda x: x['score'], reverse=True)
    return out


def generate_all(start: str, end: str) -> list:
    """全期信号。按 entry_date 升序。"""
    conn = get_conn()
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (start, end))]
    signals = []
    for i, d in enumerate(days):
        d_prev = days[i - 1] if i > 0 else None
        d_next = days[i + 1] if i + 1 < len(days) else None
        if d_prev:
            signals += t1_weak2strong(conn, d_prev, d)
        if d_next:
            signals += t2_first_board(conn, d, d_next)
            signals += t3_leader_2b(conn, d, d_next)
    conn.close()
    # 同日竞争优先级（预注册，不看结果调整）：显微镜首板 > 竞价弱转强 > 龙头二板；同战法内按各自score
    prio = {'first_board': 0, 'weak2strong': 1, 'leader_2b': 2}
    signals.sort(key=lambda x: (x['entry_date'], prio.get(x['tactic'], 9), -x['score']))
    return signals
