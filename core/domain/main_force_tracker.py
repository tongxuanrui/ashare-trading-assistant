"""
主力痕迹追踪服务 — 兑现 SOUL.md 红线 #11

基于 L2 逐笔数据追踪主力资金行为，建立"主力记忆"
板块轮动时优先推荐有主力痕迹的股票。
"""

import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta

from core.database import get_conn, get_watchlist_codes
from core.domain.sector_tracker import find_sector_for_stock, get_sector_stocks
from core.l2_pg import fetchall_dict

logger = logging.getLogger('domain.main_force')


def get_stock_main_force_flow(code: str, days: int = 5) -> Dict:
    """
    获取单只股票近期主力资金流向
    
    Args:
        code: 股票代码 (6位数字)
        days: 查询天数
    
    Returns:
        {
            'code': str,
            'total_net': float,        # 总净流入(万元)
            'daily_flows': [...],       # 每日明细
            'consecutive_in': int,      # 连续净流入天数
            'avg_daily_net': float,     # 日均净流入
            'trend': 'inflow'|'outflow'|'neutral',
        }
    """
    pure_code = code.replace('.SH', '').replace('.SZ', '')
    
    rows = fetchall_dict(
            """SELECT trade_date,
                      SUM(buy_turnover_0 + buy_turnover_1) as main_buy,
                      SUM(sell_turnover_0 + sell_turnover_1) as main_sell
               FROM l2_flow
               WHERE code = %s
                 AND trade_date >= CURRENT_DATE - %s
               GROUP BY trade_date
               ORDER BY trade_date DESC""",
            (pure_code, days)
        )
    
    if not rows:
        return {
            'code': code,
            'total_net': 0,
            'daily_flows': [],
            'consecutive_in': 0,
            'avg_daily_net': 0,
            'trend': 'neutral',
        }
    
    daily_flows = []
    total_net = 0
    consecutive_in = 0
    
    for r in rows:
        net = (r['main_buy'] or 0) - (r['main_sell'] or 0)
        net_wan = round(net / 1000000, 1)  # 分→万元
        total_net += net_wan
        daily_flows.append({
            'date': r['trade_date'],
            'net_wan': net_wan,
            'direction': 'in' if net_wan > 0 else 'out',
        })
        
        # 连续流入计数
        if net_wan > 0:
            consecutive_in += 1
        else:
            break  # 中断
    
    avg_daily = round(total_net / len(daily_flows), 1) if daily_flows else 0
    
    # 趋势判断
    if total_net > 500:  # 500万以上
        trend = 'inflow'
    elif total_net < -500:
        trend = 'outflow'
    else:
        trend = 'neutral' if total_net == 0 else ('inflow' if total_net > 0 else 'outflow')
    
    return {
        'code': code,
        'total_net': total_net,
        'daily_flows': daily_flows,
        'consecutive_in': consecutive_in,
        'avg_daily_net': avg_daily,
        'trend': trend,
    }


def get_watchlist_main_force(days: int = 5) -> List[Dict]:
    """
    获取监控池所有股票的主力资金流向排名
    
    Returns:
        按主力净流入排序的股票列表
    """
    watchlist = get_watchlist_codes()
    results = []
    
    for code in watchlist:
        flow = get_stock_main_force_flow(code, days)
        results.append(flow)
    
    results.sort(key=lambda x: -x['total_net'])
    return results


def get_main_force_memory(code: str, lookback_days: int = 20) -> Dict:
    """
    获取股票的"主力记忆"——历史大规模主力行为
    
    当板块轮动时，优先推荐有主力记忆的股票。
    
    Returns:
        {
            'code': str,
            'sector': str,
            'has_memory': bool,          # 是否有主力痕迹
            'max_single_day_inflow': float,  # 单日最大净流入
            'total_inflow_20d': float,   # 20日累计
            'inflow_days': int,          # 净流入天数
            'last_big_inflow_date': str, # 最近一次大额流入日
            'memory_score': int,         # 记忆评分(0-100)
        }
    """
    pure_code = code.replace('.SH', '').replace('.SZ', '')
    sector = find_sector_for_stock(code) or '未知'
    
    rows = fetchall_dict(
            """SELECT trade_date,
                      SUM(buy_turnover_0 + buy_turnover_1) as main_buy,
                      SUM(sell_turnover_0 + sell_turnover_1) as main_sell
               FROM l2_flow
               WHERE code = %s
                 AND trade_date >= CURRENT_DATE - %s
               GROUP BY trade_date
               ORDER BY trade_date DESC""",
            (pure_code, lookback_days)
        )
    
    if not rows:
        return {
            'code': code, 'sector': sector, 'has_memory': False,
            'memory_score': 0,
        }
    
    max_inflow = 0
    total_inflow = 0
    inflow_days = 0
    last_big_date = None
    
    for r in rows:
        net = (r['main_buy'] or 0) - (r['main_sell'] or 0)
        net_wan = net / 1000000
        
        if net_wan > 0:
            inflow_days += 1
        total_inflow += net_wan
        
        if net_wan > max_inflow:
            max_inflow = net_wan
            if net_wan > 500:
                last_big_date = r['trade_date']
    
    # 记忆评分
    score = 0
    if max_inflow > 1000:
        score += 40  # 有大额流入
    elif max_inflow > 500:
        score += 25
    elif max_inflow > 100:
        score += 10
    
    if inflow_days >= 10:
        score += 30  # 持续流入
    elif inflow_days >= 5:
        score += 20
    elif inflow_days >= 3:
        score += 10
    
    if total_inflow > 5000:
        score += 30  # 累计大量流入
    elif total_inflow > 2000:
        score += 20
    elif total_inflow > 500:
        score += 10
    
    return {
        'code': code,
        'sector': sector,
        'has_memory': score >= 30,
        'max_single_day_inflow': round(max_inflow, 1),
        'total_inflow_20d': round(total_inflow, 1),
        'inflow_days': inflow_days,
        'last_big_inflow_date': str(last_big_date) if last_big_date else None,
        'memory_score': min(score, 100),
    }


def get_sector_main_force_ranking() -> Dict[str, List[Dict]]:
    """
    按板块汇总主力痕迹，用于板块轮动时的推荐
    
    Returns:
        {sector_name: [按主力记忆评分排序的股票列表]}
    """
    watchlist = get_watchlist_codes()
    by_sector = {}
    
    for code in watchlist:
        memory = get_main_force_memory(code)
        if not memory['has_memory']:
            continue
        
        sector = memory['sector']
        by_sector.setdefault(sector, []).append(memory)
    
    # 每个板块内按记忆评分排序
    for sector in by_sector:
        by_sector[sector].sort(key=lambda x: -x['memory_score'])
    
    return by_sector


def recommend_by_main_force_memory(sector_name: str) -> List[Dict]:
    """
    板块轮动时，推荐该板块内有主力记忆的股票
    
    这是 SOUL.md 红线 #11 的核心实现：
    "板块轮动时优先推荐有主力记忆的股票"
    """
    stocks = get_sector_stocks(sector_name)
    recommendations = []
    
    for s in stocks:
        code = s['stock_code']
        memory = get_main_force_memory(code)
        
        if memory['has_memory']:
            recommendations.append({
                **s,
                'memory_score': memory['memory_score'],
                'max_inflow': memory['max_single_day_inflow'],
                'inflow_days': memory['inflow_days'],
            })
    
    recommendations.sort(key=lambda x: -x['memory_score'])
    return recommendations
