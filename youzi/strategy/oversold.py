# -*- coding: utf-8 -*-
"""
⑧ 超跌反弹策略 — 退潮/冰点期专用选股策略

补v5.2的盲区: v5.2永远不选超跌股(RSI低/均线空头), 
但退潮期强势股是陷阱, 超跌反弹反而是正道。

筛选逻辑: 10日跌>15% + 今日止跌(-1%~+3%) + RSI(6)<30
风控过滤: 拆单出货+L2大额流出 → 超跌无效
影子模式: 只推荐不上线, 待验证两周
"""
from youzi.config import SHADOW_MODE
from youzi.db import get_conn
from youzi.data.sources import get_source
import logging

logger = logging.getLogger('youzi.oversold')

# 阈值
DROP_MIN = -15       # 10日跌超15%
RSI_MAX = 30         # RSI(6)<30
STABILIZE_RANGE = (-1, 3)  # 今日涨跌幅范围

def compute(code: str, date: str) -> dict:
    """
    返回超跌评分 0-20 + 推理链
    """
    bare = code.replace('.SH','').replace('.SZ','')
    conn = get_conn()
    
    # 获取20日K线 (从主库cache_daily)
    import sqlite3
    main_db = sqlite3.connect('./data/openclaw.db', timeout=5)
    main_db.row_factory = sqlite3.Row
    
    rows = main_db.execute("""
        SELECT trade_date, close, pre_close, pct_chg, open, high, low
        FROM cache_daily WHERE code=? 
        ORDER BY trade_date DESC LIMIT 20
    """, (code,)).fetchall()
    
    if len(rows) < 11:
        main_db.close()
        return {'score': 0, 'drop_10d': 0, 'rsi6': 0, 'signal': '数据不足', 'shadow': True}
    
    rows = list(reversed(rows))
    closes = [r['close'] for r in rows]
    today = rows[-1]
    
    # ① 10日跌幅
    drop_10d = (closes[-1] - closes[-11]) / closes[-11] * 100
    
    # ② RSI(6)
    gains = sum(max(0, closes[i] - closes[i-1]) for i in range(-6, 0))
    losses = sum(max(0, closes[i-1] - closes[i]) for i in range(-6, 0))
    rsi6 = 100 - (100 / (1 + gains/losses)) if losses > 0 else 100
    
    # ③ 今日表现
    today_pct = today['pct_chg'] or 0
    
    # === 评分 ===
    score = 0
    signals = []
    
    if drop_10d <= -20:
        score += 8; signals.append(f'10日跌{drop_10d:.0f}% 深度超跌')
    elif drop_10d <= DROP_MIN:
        score += 6; signals.append(f'10日跌{drop_10d:.0f}% 超跌')
    elif drop_10d <= -10:
        score += 3; signals.append(f'10日跌{drop_10d:.0f}% 偏弱')
    
    if rsi6 < 20:
        score += 6; signals.append(f'RSI6={rsi6:.0f} 极度超卖')
    elif rsi6 < RSI_MAX:
        score += 4; signals.append(f'RSI6={rsi6:.0f} 超卖')
    
    if STABILIZE_RANGE[0] <= today_pct <= STABILIZE_RANGE[1]:
        score += 6; signals.append(f'今日{today_pct:+.1f}% 企稳')
    else:
        signals.append(f'今日{today_pct:+.1f}% 未止跌')
    
    # === 风控: 拆单+L2 ===
    try:
        from core.split_detector import detect_order_splitting
        split = detect_order_splitting(bare, date)
        if split['splitting'] or split.get('confidence', 0) >= 60:
            score = max(0, score - 10)
            signals.append(f'拆单{split["confidence"]}% 折扣')
    except:
        pass
    
    try:
        b = main_db.execute("SELECT sum(trade_price*trade_volume/10000) FROM l2_trans WHERE code=? AND trade_date=? AND bs_flag='B'", (bare, date)).fetchone()[0] or 0
        s = main_db.execute("SELECT sum(trade_price*trade_volume/10000) FROM l2_trans WHERE code=? AND trade_date=? AND bs_flag='S'", (bare, date)).fetchone()[0] or 0
        if (b-s) < -5000:
            score = 0
            signals.append(f'L2净流出{(b-s)/1e4:.0f}万')
    except:
        pass
    
    main_db.close()
    
    result = {
        'code': bare,
        'score': min(20, score),
        'drop_10d': round(drop_10d, 1),
        'rsi6': round(rsi6, 1),
        'today_pct': round(today_pct, 1),
        'signal': ' | '.join(signals),
        'shadow': SHADOW_MODE,
        'date': date
    }
    
    # 影子模式: 记录推荐
    if SHADOW_MODE and result['score'] >= 10:
        _log_shadow(result)
    
    return result


def _log_shadow(result):
    """入库影子信号"""
    try:
        conn = get_conn()
        conn.execute("""
            INSERT INTO shadow_signals (strategy, code, score, details, signal_date)
            VALUES ('oversold', ?, ?, ?, ?)
        """, (result['code'], result['score'], 
              f"drop10d={result['drop_10d']}% rsi6={result['rsi6']} today={result['today_pct']}%",
              result['date']))
        conn.commit(); conn.close()
    except Exception as e:
        logger.warning(f"Shadow log failed: {e}")
