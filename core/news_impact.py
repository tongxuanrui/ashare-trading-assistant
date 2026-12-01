# -*- coding: utf-8 -*-
"""
新闻影响分析 — 只做数据映射, 不编造结论

输入: 新闻标题+板块标签
输出: 影响的池子股票名+当前涨跌幅+L2方向
"""
import sqlite3, re
from collections import defaultdict
from core.business_store import active_watchlist_pairs, sector_for_stock

DB = './data/openclaw.db'

# 板块→池子股票映射 (从watchlist+sector_stock_map读)
_sector_stocks_cache = None
_last_cache_time = 0

def _get_sector_stocks():
    global _sector_stocks_cache, _last_cache_time
    import time
    if _sector_stocks_cache and time.time() - _last_cache_time < 300:
        return _sector_stocks_cache
    
    stocks = active_watchlist_pairs()
    
    # 建立板块映射
    sector_map = defaultdict(list)
    for code, name in stocks:
        # 查板块
        sec = sector_for_stock(code, '未知')
        sector_map[sec].append({'code': code, 'name': name})

    _sector_stocks_cache = sector_map
    _last_cache_time = time.time()
    return sector_map


def get_stock_price(code):
    """获取实时价 (cache_daily最新)"""
    try:
        db = sqlite3.connect(DB, timeout=3)
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT close, pct_chg, pre_close FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 1", (code,)).fetchone()
        db.close()
        if row:
            return {'close': row['close'], 'pct_chg': row['pct_chg'] or 0, 'pre_close': row['pre_close']}
    except:
        pass
    return None


def analyze_impact(news_categories: dict) -> dict:
    """
    分析新闻影响的池子股票
    news_categories: {'芯片': 3, '原油': 2, ...}  板块→新闻条数
    
    返回: 每板块对应的池子内股票+实时涨跌
    """
    sector_stocks = _get_sector_stocks()
    today = __import__('datetime').datetime.now().strftime('%Y-%m-%d')
    db = sqlite3.connect(DB, timeout=5)
    db.row_factory = sqlite3.Row
    
    impact = {}
    
    for sector, count in news_categories.items():
        if sector not in sector_stocks:
            continue
        
        stocks = sector_stocks[sector]
        affected = []
        
        for s in stocks[:5]:  # 每板块最多5只
            code = s['code']
            price = get_stock_price(code)
            if not price:
                continue
            
            # L2方向确认
            bare = code.replace('.SH','').replace('.SZ','')
            try:
                from core.l2_pg import fetchone
                b = fetchone("SELECT sum(trade_price*trade_volume/10000) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='B'", (bare, today))[0] or 0
                s2 = fetchone("SELECT sum(trade_price*trade_volume/10000) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='S'", (bare, today))[0] or 0
                l2_dir = '⬆' if b > s2 else ('⬇' if s2 > b else '=')
            except:
                l2_dir = '?'
            
            affected.append({
                'code': code,
                'name': s['name'],
                'pct': round(price['pct_chg'], 2),
                'l2_dir': l2_dir
            })
        
        if affected:
            impact[sector] = {
                'news_count': count,
                'stocks': affected
            }
    
    db.close()
    return impact


def format_impact_line(impact: dict, max_sectors: int = 3) -> str:
    """格式化影响摘要 (一条消息)"""
    if not impact:
        return ''
    
    lines = ["\n📊 池子影响:"]
    
    for i, (sector, data) in enumerate(sorted(impact.items(), 
            key=lambda x: x[1]['news_count'], reverse=True)):
        if i >= max_sectors:
            break
        
        stocks_str = []
        for s in data['stocks'][:3]:
            stocks_str.append(f"{s['name']}({s['pct']:+.1f}%{s['l2_dir']})")
        
        lines.append(f"  {sector}({data['news_count']}条): {' '.join(stocks_str)}")
    
    return '\n'.join(lines)
