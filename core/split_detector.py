# -*- coding: utf-8 -*-
"""
拆单检测模块 — 三层验证: 时间聚类+价位聚类+大小单均价偏离
可插拔: 只读l2_trans, 不依赖v5.2
"""
from core.l2_pg import connect_compat
from typing import Dict, Tuple

DB_PATH = './data/openclaw.db'

def detect_order_splitting(code: str, date: str) -> Dict:
    """
    三层拆单检测
    Returns:
        {'splitting': bool, 'signals': [...], 'confidence': 0-100}
    """
    db = connect_compat()
    signals = []
    score = 0
    s_clusters = 0
    b_clusters = 0
    
    try:
        # 1. 时间聚类: 同秒≥5笔同向单 (排除开盘集合竞价9:25-9:31)
        r = db.execute(f"""
            SELECT trade_time, bs_flag, COUNT(*) as cnt
            FROM l2_trans WHERE code=? AND trade_date=?
            AND trade_time NOT BETWEEN '925000' AND '931000'
            GROUP BY trade_time, bs_flag HAVING COUNT(*)>=5
            ORDER BY COUNT(*) DESC
        """, (code, date)).fetchall()
        
        b_clusters = sum(1 for rr in r if rr['bs_flag'] == 'B')
        s_clusters = sum(1 for rr in r if rr['bs_flag'] == 'S')
        total_clusters = b_clusters + s_clusters
        
        if total_clusters > 0 and s_clusters > b_clusters * 1.5:
            signals.append(f'时间聚类: 卖{s_clusters}组 vs 买{b_clusters}组(程序化卖出)')
            score += 30
        elif total_clusters > 10:
            signals.append(f'时间聚类: {total_clusters}组(高频交易特征)')
            score += 15
    except Exception:
        pass
    
    try:
        # 2. 价位聚类: 卖单集中在某些价位
        r2 = db.execute(f"""
            SELECT ROUND(trade_price::numeric, 1) as tick,
                   SUM(CASE WHEN bs_flag='S' THEN trade_volume ELSE 0 END) -
                   SUM(CASE WHEN bs_flag='B' THEN trade_volume ELSE 0 END) as net_sell
            FROM l2_trans WHERE code=? AND trade_date=?
            GROUP BY tick HAVING COUNT(*)>50
            ORDER BY net_sell DESC
        """, (code, date)).fetchall()
        
        heavy_sell_ticks = [rr for rr in r2 if rr['net_sell'] > 5000]
        if len(heavy_sell_ticks) >= 5:
            signals.append(f'价位聚类: {len(heavy_sell_ticks)}个价位卖压集中(系统性卖出)')
            score += 25
        elif len(heavy_sell_ticks) >= 3:
            signals.append(f'价位聚类: {len(heavy_sell_ticks)}个价位有卖压')
            score += 10
    except Exception:
        pass
    
    try:
        # 3. 大小单均价偏离: 大卖均价≈小卖均价 → 同源操作
        r3 = db.execute(f"""
            SELECT CASE WHEN trade_price*trade_volume>=500000 THEN 'big' ELSE 'small' END as tier,
                   bs_flag, AVG(trade_price) as avg_price, COUNT(*) as cnt
            FROM l2_trans WHERE code=? AND trade_date=?
            GROUP BY tier, bs_flag
        """, (code, date)).fetchall()
        
        big_sell_price = None; small_sell_price = None
        for rr in r3:
            if rr['tier'] == 'big' and rr['bs_flag'] == 'S':
                big_sell_price = rr['avg_price']
            if rr['tier'] == 'small' and rr['bs_flag'] == 'S':
                small_sell_price = rr['avg_price']
        
        if big_sell_price and small_sell_price:
            deviation = abs(big_sell_price - small_sell_price) / small_sell_price * 100
            if deviation < 0.5:
                signals.append(f'均价偏离: 大卖{big_sell_price:.2f}≈小卖{small_sell_price:.2f}(仅差{deviation:.1f}% → 同源出货)')
                score += 25
            elif deviation < 1.0:
                signals.append(f'均价偏离: {deviation:.1f}%(偏小,可疑)')
                score += 10
    except Exception:
        pass
    
    db.close()
    
    # 判断方向: 拆买入(吸筹) vs 拆卖出(出货)
    is_sell = s_clusters > b_clusters * 1.5
    is_buy = b_clusters > s_clusters * 1.5
    splitting = score >= 60 and is_sell
    accumulation = score >= 60 and is_buy
    
    label = ''
    if splitting:
        label = f'[拆单出货{score}%]'
    elif accumulation:
        label = f'[拆单吸筹{score}%]'
    elif score >= 40:
        label = f'[可疑{score}%]'
    
    return {
        'splitting': splitting,
        'accumulation': accumulation,
        'signals': signals,
        'confidence': min(score, 100),
        'label': label
    }


if __name__ == '__main__':
    # 测试鸣志今天
    r = detect_order_splitting('603728', '2026-06-10')
    print(f"鸣志电器: splitting={r['splitting']} conf={r['confidence']}")
    for s in r['signals']:
        print(f"  {s}")
    print(f"  标签: {r['label']}")
