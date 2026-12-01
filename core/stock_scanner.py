# -*- coding: utf-8 -*-
"""
全市场股性扫描器 — 5000+只中捞活跃股入观察池
v5.2只评池内股，本扫描器负责往池里加新货

数据源: realtime-news.top tushare代理 (高速, 不限流)
"""
import sys
sys.path.insert(0, '.')

import sqlite3, json, requests
from datetime import datetime, timedelta
from collections import defaultdict

DB = './data/openclaw.db'
scan_db = './data/stock_scanner.db'  # 独立追踪库

# 筛选参数
MIN_TURNOVER = 3.0      # 日换手>=3% (够活跃)
MIN_AMOUNT = 100       # 日成交额>=1亿=10000万=100百万=1e8千元
MAX_PRICE = 100         # 股价<100 (散户友好)
MIN_PRICE = 5           # 股价>=5 (排除低价垃圾)
MAX_MARKET_CAP = 500    # 市值<500亿 (中小盘弹性好)
EXCLUDE_ST = True       # 排除ST
EXCLUDE_KE_CHUANG = True # 排除科创板(散户参与少)
MAX_SCORE = 100
api_key = ''

def _proxy_call(api_name, params, fields=''):
    """内部代理调用 — 复用具名session"""
    from core.tushare_proxy import get_proxy
    values = dict(params or {})
    if fields:
        values["fields"] = fields
    return getattr(get_proxy(), api_name)(**values)

def norm_date(d):
    return d.replace('-','') if '-' in str(d) else str(d)

def get_trade_date():
    d = datetime.now()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.strftime('%Y-%m-%d')

def scan(date_str=None):
    """
    主扫描: 盘中用昨日日线+rt_k实时价, 盘后用当日全量
    盘中模式: 用前一日daily数据筛选, rt_k补实时价
    盘后模式: 用当日daily全量数据
    """
    if date_str is None:
        date_str = get_trade_date()
    
    now = datetime.now()
    h = now.hour
    is_intraday = 9 <= h <= 14
    snapshot_tag = f"{now.strftime('%H:%M')}" if is_intraday else "收盘"
    
    print(f"[扫描器] {snapshot_tag}快照 {date_str}")
    
    from core.tushare_client import ts_call
    import pandas as pd
    
    d = norm_date(date_str)
    
    # 选数据源: 盘中用昨日, 盘后用当日
    if is_intraday:
        prev = datetime.now() - timedelta(days=1)
        while prev.weekday() >= 5: prev -= timedelta(days=1)
        scan_date = norm_date(prev.strftime('%Y-%m-%d'))
        print(f"  盘中模式: 用{scan_date}日线+rt_k实时价")
    else:
        scan_date = d
    
    # 1. 获取日线数据(走代理,不限流)
    try:
        df = _proxy_call('daily', {'trade_date': scan_date}, 
                        'ts_code,close,pct_chg,amount,high,low,pre_close,vol')
        if len(df) == 0:
            print("  daily无数据")
            return [], []
    except Exception as e:
        print(f"  daily失败: {e}")
        return [], []
    
    print(f"  全市场: {len(df)} 只股票")
    
    # 2. 基础过滤
    df = df[df['close'].between(MIN_PRICE, MAX_PRICE)]
    df = df[df['amount'] / 1000 >= 100]  # >=10万元成交额(排除僵尸)
    df = df[df['pct_chg'].notna()]
    
    # 获取股票基本信息(排除ST/科创)
    name_map = {}
    try:
        basic = _proxy_call('stock_basic', {'list_status': 'L'}, 'ts_code,name')
        if basic is not None and len(basic) > 100:
            valid_codes = set()
            for _, r in basic.iterrows():
                code = str(r['ts_code'])[:6]
                name = str(r.get('name',''))
                if EXCLUDE_ST and 'ST' in name:
                    continue
                if EXCLUDE_KE_CHUANG and code.startswith('688'):
                    continue
                valid_codes.add(code)
                name_map[code] = name
            if len(valid_codes) > 100:
                before = len(df)
                df = df[df['ts_code'].str[:6].isin(valid_codes)]
                print(f"  过滤ST/科创: {before} -> {len(df)}只")
    except Exception as e:
        print(f"  stock_basic跳过({e}), {len(df)}只")
    
    if len(df) == 0:
        return [], []
    
    # 盘中不补实时价 — tushare限流50次/分钟, 用昨日daily即可
    rt_prices = {}
    
    # 3. 股性评分 (7维度,每项0-14,总分100)
    scores = []
    
    for _, r in df.iterrows():
        code = r['ts_code'][:6]
        # 用rt_k实时价或日线价
        close = rt_prices.get(code, r['close'])
        pct = r.get('pct_chg', 0) or 0
        if is_intraday and code in rt_prices:
            try:
                pct = round((rt_prices[code] - r['pre_close']) / r['pre_close'] * 100, 2)
            except:
                pass
        vol = r.get('vol', 0) or 0
        amount = (r.get('amount', 0) or 0) / 1000  # 万元
        
        # 计算换手率 (成交量/流通股本)
        turnover = 0
        try:
            # vol是手, 流通股本用日线的float_share
            pass
        except:
            pass
        
        # 简化为用成交额替代
        score = 0
        
        # A. 当日强度 (0-20): 涨跌幅方向+幅度
        if pct >= 5: score += 20
        elif pct >= 3: score += 15
        elif pct >= 1: score += 10
        elif pct > 0: score += 5
        elif pct >= -1: score += 3
        elif pct >= -3: score += 1
        else: score += 0
        
        # B. 量能活跃 (0-15): 成交额
        if amount >= 50000: score += 15
        elif amount >= 20000: score += 12
        elif amount >= 10000: score += 8
        elif amount >= 5000: score += 5
        else: score += 2
        
        # C. 价格位置 (0-15): 中间价位最友好
        if 10 <= close <= 50: score += 15
        elif 5 <= close <= 100: score += 10
        else: score += 5
        
        # D. 连涨标记 (0-10): 强趋势股优先
        # (需历史数据,先用当日涨幅)
        if pct > 0: score += 5
        if pct > 2: score += 5
        
        # E. 振幅弹性 (0-15): 有振幅才能短线
        amp = (r.get('high', close) - r.get('low', close)) / (r.get('pre_close', close) or close) * 100
        if 3 <= amp <= 8: score += 15  # 甜蜜区间
        elif 2 <= amp <= 10: score += 10
        elif amp < 2: score += 3       # 太死
        else: score += 5               # 太疯
        
        # F. 趋势方向 (0-15): 站上MA20? (简化为涨幅正)
        if pct > 0: score += 10
        if pct > 1: score += 5
        
        # G. 回调企稳标记 (0-10): 跌完反弹优先
        pre_close = r.get('pre_close', close) or close
        if close > pre_close and pct > 0:
            score += 5  # 红盘收
            if r.get('low', close) < pre_close and r.get('high', close) > pre_close:
                score += 5  # 探底回升
        
        scores.append({
            'code': code,
            'name': name_map.get(code, ''),
            'close': close,
            'pct_chg': round(pct, 2),
            'amount': round(amount, 0),
            'score': min(100, score),
            'date': date_str
        })
    
    # 4. 按分数排序
    scores.sort(key=lambda x: x['score'], reverse=True)
    
    # 5. 去同板块 — 暂用简易去重(无sector映射时跳过)
    try:
        from core.db.cache import get_sector_for_code
        sector_groups = defaultdict(list)
        for s in scores:
            sec = get_sector_for_code(s['code']) or '未知'
            sector_groups[sec].append(s)
        filtered = []
        for sec, stocks in sector_groups.items():
            filtered.extend(stocks[:3])
    except:
        filtered = scores  # 每板块最多3只
    
    filtered.sort(key=lambda x: x['score'], reverse=True)
    
    print(f"  评分完成: {len(scores)}只 → 去重后{len(filtered)}只")
    
    # 6.     # 6.     # 6. 入库追踪 — 存所有分+排名(排名用于稳定度计算)
    for i, s in enumerate(filtered):
        s['rank'] = i + 1
    save_to_db(filtered, snapshot_tag)
    
    # 7. 对比v5.2池子,标记已在池的
    pool_codes = get_current_pool_codes()
    for s in filtered:
        s['in_pool'] = s['code'] in pool_codes
    
    new_to_pool = [s for s in filtered if not s['in_pool'] and s['score'] >= 70]
    
    # 写入建议表
    if new_to_pool:
        save_suggestions(new_to_pool)
    
    # 更新候选池(两层池子中间层) — 只盘后更新, 盘中只警报
    if not is_intraday:
        try:
            from core.candidate_pool import update_candidate_pool, format_promotion_alert
            from core.candidate_pool import get_warming_candidates, format_warming_alert
            pool_stats = update_candidate_pool(filtered, date_str)
            print(f"  候选池: {pool_stats['total_candidates']}只 晋级{len(pool_stats['promoted'])}只 淘汰{pool_stats['expired']}只")
            
            if pool_stats['promoted']:
                from core.feishu_bot import send_text_message
                alert = format_promotion_alert(pool_stats['promoted'])
                if alert: send_text_message(alert)
            
            warming = get_warming_candidates()
            if warming:
                from core.feishu_bot import send_text_message
                w_alert = format_warming_alert(warming)
                if w_alert: send_text_message(w_alert)
        except Exception as e:
            print(f"  候选池更新跳过: {e}")
    
    print(f"  建议入池(>=70分+不在池): {len(new_to_pool)}只")
    
    return filtered[:30], new_to_pool


def save_to_db(candidates, snapshot_tag=''):
    """追踪入库"""
    conn = sqlite3.connect(scan_db, timeout=10)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scanner_track (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT, scan_date TEXT, score INTEGER,
            pct_chg REAL, amount REAL, in_pool INTEGER DEFAULT 0,
            snapshot_time TEXT DEFAULT '15:00',
            added_to_pool TEXT, removed_date TEXT,
            UNIQUE(code, scan_date, snapshot_time)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scanner_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT, suggest_date TEXT, score INTEGER,
            sector TEXT, reason TEXT, status TEXT DEFAULT 'pending',
            UNIQUE(code, suggest_date)
        )
    """)
    
    for c in candidates:
        try:
            conn.execute("""
                INSERT OR REPLACE INTO scanner_track (code, name, scan_date, score, pct_chg, amount, in_pool, snapshot_time, rank)
                VALUES (?,?,?,?,?,?,?,?,?)
            """, (c['code'], c.get('name',''), c['date'], c['score'], 
                  c['pct_chg'], c['amount'], 1 if c.get('in_pool') else 0, snapshot_tag, c.get('rank', 0)))
        except:
            pass
    
    conn.commit()
    conn.close()


def save_suggestions(candidates, snapshot_tag=''):
    """写建议入池表"""
    conn = sqlite3.connect(scan_db, timeout=10)
    for c in candidates:
        try:
            conn.execute("""
                INSERT OR REPLACE INTO scanner_suggestions 
                (code, name, suggest_date, score, reason, status)
                VALUES (?,?,?,?,?,?)
            """, (c['code'], c.get('name',''), c['date'], c['score'],
                  f"股性分{c['score']}/{MAX_SCORE} 涨幅{c['pct_chg']:+.1f}%", 'pending'))
        except:
            pass
    conn.commit()
    conn.close()


def get_current_pool_codes():
    """获取当前监控池代码"""
    try:
        from core.business_store import active_watchlist_codes
        return set(active_watchlist_codes())
    except:
        return set()


def get_pool_suggestions(min_score=70, limit=10):
    """获取建议入池的新股"""
    conn = sqlite3.connect(scan_db, timeout=5)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("""
        SELECT * FROM scanner_suggestions 
        WHERE score >= ? AND status='pending'
        ORDER BY score DESC LIMIT ?
    """, (min_score, limit)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def format_suggestions(suggestions):
    """格式化推送"""
    if not suggestions:
        return "无建议入池新股"
    
    lines = ["[股性扫描·建议入池]"]
    for i, s in enumerate(suggestions[:10], 1):
        lines.append(f"  {i}. {s['name']}({s['code']}) {s['score']}分 {s.get('sector','')}")
        if s.get('reason'):
            lines.append(f"     {s['reason']}")
    
    return '\n'.join(lines)


if __name__ == '__main__':
    today = get_trade_date()
    print(f"扫描日期: {today}")
    top, new = scan(today)
    
    print(f"\n{'='*60}")
    print(f"TOP20 股性评分:")
    for i, s in enumerate(top[:20], 1):
        inpool = ' [池]' if s.get('in_pool') else ''
        print(f"  {i:2d}. {s['name']:8s} {s['code']} {s['score']:3d}分 {s['pct_chg']:+5.1f}% {s['amount']:6.0f}万{inpool}")
    
    if new:
        print(f"\n建议入池 {len(new)} 只:")
        for s in new[:10]:
            print(f"  + {s['name']:8s} {s['code']} {s['score']}分")
