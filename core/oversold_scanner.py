# -*- coding: utf-8 -*-
"""
超跌反弹评分模块 — v5.2第8维度
退潮/冰点期自动激活，找"跌透企稳"的股
"""
import sys
sys.path.insert(0, '.')

import sqlite3
from datetime import datetime, timedelta

DB = './data/openclaw.db'

# 评分参数
DROP_THRESHOLD = -15    # 10日跌超15%
RSI_OVERSOLD = 30       # RSI(6)<30
TODAY_RANGE = (-1, 3)   # 今日-1%到+3%

def calc_oversold_score(code: str, date: str = None) -> dict:
    """
    计算超跌反弹分数 0-20
    返回: {'score': 0-20, 'drop_10d': %, 'rsi6': value, 'signal': str}
    """
    if date is None:
        date = datetime.now().strftime('%Y-%m-%d')
    
    db = sqlite3.connect(DB, timeout=5)
    db.row_factory = sqlite3.Row
    
    # 获取20日K线
    rows = db.execute("""
        SELECT trade_date, close, pre_close, pct_chg 
        FROM cache_daily WHERE code=? 
        ORDER BY trade_date DESC LIMIT 20
    """, (code,)).fetchall()
    
    if len(rows) < 11:
        db.close()
        return {'score': 0, 'drop_10d': 0, 'rsi6': 0, 'signal': '数据不足'}
    
    rows = list(reversed(rows))  # 从旧到新
    closes = [r['close'] for r in rows]
    today_row = rows[-1]
    
    # ① 10日跌幅
    close_10d_ago = closes[-11]  # 10个交易日前
    close_today = closes[-1]
    drop_10d = (close_today - close_10d_ago) / close_10d_ago * 100
    
    # ② RSI(6)
    gains = sum(max(0, closes[i] - closes[i-1]) for i in range(-6, 0))
    losses = sum(max(0, closes[i-1] - closes[i]) for i in range(-6, 0))
    if losses == 0:
        rsi6 = 100
    else:
        rs = gains / losses
        rsi6 = 100 - (100 / (1 + rs))
    
    # ③ 今日表现
    today_pct = today_row['pct_chg'] or 0
    if today_row['pre_close'] and today_row['pre_close'] > 0:
        today_pct = (today_row['close'] - today_row['pre_close']) / today_row['pre_close'] * 100
    
    # === 评分 ===
    score = 0
    signals = []
    
    # 跌幅分 (0-8): 跌越多分越高
    if drop_10d <= -20:
        score += 8
        signals.append(f'10日跌{drop_10d:.0f}% 深度超跌')
    elif drop_10d <= DROP_THRESHOLD:
        score += 6
        signals.append(f'10日跌{drop_10d:.0f}% 超跌')
    elif drop_10d <= -10:
        score += 3
        signals.append(f'10日跌{drop_10d:.0f}% 偏弱')
    else:
        signals.append(f'10日仅跌{drop_10d:.0f}% 不够')
    
    # RSI分 (0-6)
    if rsi6 < 20:
        score += 6
        signals.append(f'RSI6={rsi6:.0f} 极度超卖')
    elif rsi6 < RSI_OVERSOLD:
        score += 4
        signals.append(f'RSI6={rsi6:.0f} 超卖')
    else:
        signals.append(f'RSI6={rsi6:.0f} 未超卖')
    
    # 止跌分 (0-6)
    if TODAY_RANGE[0] <= today_pct <= TODAY_RANGE[1]:
        score += 6
        signals.append(f'今日{today_pct:+.1f}% 企稳')
    elif today_pct < TODAY_RANGE[0]:
        signals.append(f'今日{today_pct:+.1f}% 还在跌')
    else:
        signals.append(f'今日{today_pct:+.1f}% 反弹过大(非超跌型)')
    
    # 额外: 连续2日止跌加分
    if len(closes) >= 2:
        prev = closes[-2]
        prev_close = (prev - closes[-3]) / closes[-3] * 100 if len(closes) >= 3 else 0
        if prev_close > -1 and today_pct > -1:
            score += 2
            signals.append('连续2日止跌')
    
    # === 风控过滤: 拆单+L2 ===
    try:
        from core.split_detector import detect_order_splitting
        split = detect_order_splitting(code.replace('.SH','').replace('.SZ',''), date)
        if split['splitting'] or split.get('confidence', 0) >= 60:
            score = max(0, score - 10)  # 拆单高置信度 → 扣10分
            signals.append(f'拆单可疑{split["confidence"]}%, 超跌折扣')
    except:
        pass
    
    try:
        from core.l2_pg import fetchone
        b = fetchone("SELECT sum(trade_price*trade_volume/10000) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='B'", (code.replace('.SH','').replace('.SZ',''), date))[0] or 0
        s = fetchone("SELECT sum(trade_price*trade_volume/10000) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='S'", (code.replace('.SH','').replace('.SZ',''), date))[0] or 0
        if (b-s) < -5000:  # 大额净流出
            score = 0
            signals.append(f'L2大额净流出{(b-s)/1e4:.0f}万, 超跌无效')
    except:
        pass
    
    db.close()
    return {
        'score': min(20, score),
        'drop_10d': round(drop_10d, 1),
        'rsi6': round(rsi6, 1),
        'today_pct': round(today_pct, 1),
        'signal': ' | '.join(signals[:3])
    }


def scan_pool_oversold(pool_codes: list, date: str = None) -> list:
    """扫描池子超跌候选"""
    results = []
    for code in pool_codes:
        bare = code.replace('.SH','').replace('.SZ','')
        r = calc_oversold_score(code, date)
        if r['score'] >= 10:  # >=10分才报告
            results.append({
                'code': bare,
                'oversold_score': r['score'],
                'drop_10d': r['drop_10d'],
                'rsi6': r['rsi6'],
                'today_pct': r['today_pct'],
                'signal': r['signal']
            })
    results.sort(key=lambda x: x['oversold_score'], reverse=True)
    return results
