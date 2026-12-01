"""
板块轮动追踪服务 — 兑现 SOUL.md 红线 #10/#11/#13/#28

功能:
  1. 板块-个股映射查询
  2. 板块热度排序
  3. 轮动周期识别 (启动/主升/高潮/退潮)
  4. 主力痕迹回溯 (同板块个股资金记忆)
  5. 板块内龙头对比选股

数据来源: sector_stock_map, sector_rotation_history, moneyflow 缓存
"""

import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime

from core.database import get_conn, get_watchlist_codes, get_current_holdings
from core.business_store import (
    active_sector_rows, active_sector_names, stocks_for_sector,
    sector_for_stock,
)

logger = logging.getLogger('domain.sector')


# 板块周期阶段
CYCLE_STARTUP = 'startup'       # 启动期 - 资金开始流入
CYCLE_UPTREND = 'uptrend'       # 主升期 - 放量上涨
CYCLE_CLIMAX = 'climax'         # 高潮期 - 涨停潮
CYCLE_DECLINE = 'decline'       # 退潮期 - 资金流出

CYCLE_LABELS = {
    CYCLE_STARTUP: '启动期',
    CYCLE_UPTREND: '主升期', 
    CYCLE_CLIMAX: '高潮期',
    CYCLE_DECLINE: '退潮期',
}


def get_sector_map() -> List[Dict]:
    """
    获取板块-个股映射（仅活跃的）
    
    Returns:
        [{'sector_name': str, 'stock_code': str, 'stock_name': str, 
          'stock_role': 'leader'|'mid_cap', 'priority': int}, ...]
    """
    return active_sector_rows()


def get_sectors() -> List[str]:
    """获取所有活跃板块名"""
    return active_sector_names()


def get_sector_stocks(sector_name: str, role: str = None) -> List[Dict]:
    """
    获取某板块下的股票列表
    
    Args:
        sector_name: 板块名
        role: 筛选角色 (leader/mid_cap/None=全部)
    """
    return stocks_for_sector(sector_name, role)


def find_sector_for_stock(code: str) -> Optional[str]:
    """Look up the authoritative PostgreSQL sector mapping."""
    return sector_for_stock(code)


def get_sector_rotation_history(sector_name: str, months: int = 3) -> List[Dict]:
    """获取板块历史轮动记录"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM sector_rotation_history WHERE sector_name=? ORDER BY rotation_month DESC LIMIT ?",
            (sector_name, months)
        ).fetchall()
    return [dict(r) for r in rows]


def identify_cycle_phase(sector_name: str) -> Dict:
    """
    识别板块当前所处周期阶段
    
    判断依据:
    - 资金流方向 (最近记录 vs 上月)
    - 涨幅变化趋势
    - 是否还在热点
    
    Returns:
        {'phase': str, 'label': str, 'confidence': str, 'signals': [str]}
    """
    history = get_sector_rotation_history(sector_name, months=3)
    
    if not history:
        return {
            'phase': CYCLE_STARTUP,
            'label': '启动期(数据不足)',
            'confidence': '低',
            'signals': ['历史数据不足，默认启动期'],
            'latest_perf': 0,
            'latest_fund_flow': 0,
            'is_hot': False,
        }
    
    latest = history[0]
    signals = []
    
    # 判断依据1: 资金流向
    fund_flow = latest.get('fund_flow', 0) or 0
    if len(history) >= 2:
        prev_flow = history[1].get('fund_flow', 0) or 0
    else:
        prev_flow = 0
    
    # 判断依据2: 涨跌幅
    perf = latest.get('performance_pct', 0) or 0
    is_hot = latest.get('is_hot', 0)
    
    # 综合判断
    if is_hot and perf >= 15 and fund_flow > prev_flow:
        phase = CYCLE_CLIMAX
        signals.append(f'涨幅{perf}%且资金加速流入')
    elif is_hot and perf >= 5 and fund_flow > 0:
        phase = CYCLE_UPTREND
        signals.append(f'涨幅{perf}%，资金持续流入')
    elif fund_flow > 0 and perf < 5:
        phase = CYCLE_STARTUP
        signals.append('资金开始流入，涨幅尚小')
    elif fund_flow < 0 or perf < 0:
        phase = CYCLE_DECLINE
        signals.append(f'资金流出{abs(fund_flow/10000):.0f}万，板块降温')
    else:
        phase = CYCLE_STARTUP
        signals.append('信号不明确，默认启动期')
    
    # 置信度
    if len(history) >= 3:
        confidence = '高'
    elif len(history) >= 2:
        confidence = '中'
    else:
        confidence = '低'
    
    return {
        'phase': phase,
        'label': CYCLE_LABELS.get(phase, '未知'),
        'confidence': confidence,
        'signals': signals,
        'latest_perf': perf,
        'latest_fund_flow': fund_flow,
        'is_hot': bool(is_hot),
    }


def get_sector_heat_ranking() -> List[Dict]:
    """
    板块热度排名 — 基于历史和当前数据
    
    Returns:
        按热度排序的板块列表
    """
    sectors = get_sectors()
    ranking = []
    
    for sector in sectors:
        phase_info = identify_cycle_phase(sector)
        stocks = get_sector_stocks(sector)
        leaders = [s for s in stocks if s['stock_role'] == 'leader']
        
        # 计算热度分
        heat_score = 0
        if phase_info['is_hot']:
            heat_score += 40
        if phase_info['phase'] == CYCLE_CLIMAX:
            heat_score += 30
        elif phase_info['phase'] == CYCLE_UPTREND:
            heat_score += 20
        elif phase_info['phase'] == CYCLE_STARTUP:
            heat_score += 10
        
        ranking.append({
            'sector_name': sector,
            'phase': phase_info['label'],
            'heat_score': heat_score,
            'perf': phase_info.get('latest_perf', 0),
            'leader_count': len(leaders),
            'total_stocks': len(stocks),
            'leaders': [l['stock_name'] for l in leaders[:3]],
        })
    
    ranking.sort(key=lambda x: -x['heat_score'])
    return ranking


def find_stocks_in_same_sector(code: str) -> List[Dict]:
    """
    同板块选股 — 找到同一板块内的所有标的并按优先级排序
    
    这是 SOUL.md 红线 #13 的核心实现
    """
    sector = find_sector_for_stock(code)
    if not sector:
        return []
    
    all_stocks = get_sector_stocks(sector)
    
    # 标记哪些在监控池中
    watchlist = set(get_watchlist_codes())
    holdings = set(get_current_holdings().keys())
    
    for s in all_stocks:
        sc = s['stock_code']
        # 尝试匹配
        matched = False
        for wl_code in watchlist | holdings:
            if sc in wl_code or wl_code.startswith(sc):
                s['in_watchlist'] = True
                s['matched_code'] = wl_code
                matched = True
                break
        if not matched:
            s['in_watchlist'] = False
            s['matched_code'] = None
        
        s['is_holding'] = any(sc in hc or hc.startswith(sc) for hc in holdings)
    
    # 排序：龙头优先，监控池内的优先
    all_stocks.sort(key=lambda x: (
        0 if x['stock_role'] == 'leader' else 1,
        0 if x['in_watchlist'] else 1,
        x.get('priority', 99)
    ))
    
    return all_stocks


def get_sector_summary() -> Dict:
    """
    生成板块总览 — 供盘前简报和盘中监控使用
    
    Returns:
        {
            'hot_sectors': [...],   # 热门板块
            'cooling_sectors': [...], # 降温板块
            'watchlist_by_sector': {...}, # 监控池按板块分组
            'recommendation': str,     # 板块轮动建议
        }
    """
    ranking = get_sector_heat_ranking()
    
    hot = [r for r in ranking if r['heat_score'] >= 40][:3]
    cooling = [r for r in ranking if r['heat_score'] < 30][:3]
    
    # 监控池按板块分组
    watchlist = get_watchlist_codes()
    holdings = get_current_holdings()
    all_codes = set(watchlist) | set(holdings.keys())
    
    watchlist_by_sector = {}
    for code in all_codes:
        sector = find_sector_for_stock(code)
        if sector:
            watchlist_by_sector.setdefault(sector, []).append(code)
    
    # 建议
    if hot:
        hot_names = [h['sector_name'] for h in hot]
        rec = f"当前热点: {', '.join(hot_names)}。优先关注板块内龙头股，注意{hot[0]['phase']}风险。"
    else:
        rec = "暂无明确热点板块，观望为主。"
    
    return {
        'hot_sectors': hot,
        'cooling_sectors': cooling,
        'watchlist_by_sector': watchlist_by_sector,
        'recommendation': rec,
        'updated_at': datetime.now().isoformat(),
    }
