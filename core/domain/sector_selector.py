"""
第二层：板块精选引擎 — 热点板块 → 龙头筛选 → 多维评分 → Top2输出

流程:
  1. sector_tracker 找出今日热点板块
  2. sector_stock_map 拉取板块龙头中军列表
  3. main_force_tracker 过滤主力净流入的标的
  4. five_dimension 技术面评分
  5. L2验证活跃度
  6. 输出每板块Top2
"""

import logging
from typing import Dict, List, Optional
from datetime import datetime

from core.database import get_conn, get_watchlist_codes
from core.business_store import stocks_for_sector

logger = logging.getLogger('domain.sector_selector')


def select_sector_picks(min_heat_score: int = 30, top_n: int = 2) -> Dict:
    """
    板块精选 — 一次调用完成全流程
    
    Returns:
        {
            'hot_sectors': [...],
            'picks': [               # 精选标的
                {
                    'code': str,
                    'name': str,
                    'sector': str,
                    'role': 'leader'|'mid_cap',
                    'five_dim_score': int,
                    'main_force_score': int,
                    'l2_active_days': int,
                    'composite_score': int,   # 综合分
                    'reasons': [str],
                }
            ],
            'summary': str,
        }
    """
    # ═══ Step 1: 今日热点板块 ═══
    from core.domain.sector_tracker import get_sector_heat_ranking
    
    ranking = get_sector_heat_ranking()
    hot_sectors = [r for r in ranking if r['heat_score'] >= min_heat_score]
    
    if not hot_sectors:
        return {
            'hot_sectors': [],
            'picks': [],
            'summary': '今日无热点板块',
            'timestamp': datetime.now().isoformat(),
        }
    
    # ═══ Step 2: 拉取候选标的 ═══
    candidates = []
    for sector_info in hot_sectors:
        sector_name = sector_info['sector_name']
        rows = sorted(
            stocks_for_sector(sector_name),
            key=lambda row: (
                row.get('stock_role') != 'leader',
                row.get('priority') or 999,
            ),
        )
        for r in rows:
            code = r['stock_code']
            pure = code.replace('.SH', '').replace('.SZ', '')
            candidates.append({
                'code': pure,
                'sector': sector_name,
                'role': r['stock_role'],
                'sector_heat': sector_info['heat_score'],
                'sector_phase': sector_info['phase'],
            })
    
    if not candidates:
        return {'hot_sectors': hot_sectors, 'picks': [], 'summary': '无候选标的'}
    
    # 去重（同一只股票可能在多个板块中，保留热度最高那个）
    seen = {}
    for c in candidates:
        code = c['code']
        if code not in seen or c['sector_heat'] > seen[code]['sector_heat']:
            seen[code] = c
    candidates = list(seen.values())
    
    # ═══ 风险过滤 ═══
    from core.database import get_conn as _gc
    with _gc() as conn:
        filtered_candidates = []
        for c in candidates:
            code = c['code']
            # 排除ST/退市
            row = conn.execute(
                "SELECT name FROM cache_stock_basic WHERE code=? AND (name LIKE '%ST%' OR name LIKE '%退%')",
                (code,)
            ).fetchone()
            if row:
                continue
            
            # 排除科创板688（高风险，不适合做T）
            if code.startswith('688'):
                continue
            
            filtered_candidates.append(c)
    
    candidates = filtered_candidates
    
    # ═══ Step 3: 主力资金过滤 ═══
    from core.domain.main_force_tracker import get_stock_main_force_flow
    
    filtered = []
    for c in candidates:
        flow = get_stock_main_force_flow(c['code'], days=5)
        net = flow.get('total_net', 0) or 0
        trend = flow.get('trend', 'neutral')
        
        # 只保留主力没有明显流出的（neutral/inflow）
        if trend != 'outflow':
            filtered.append({
                **c,
                'main_force_net': net,
                'main_force_trend': trend,
            })
    
    if not filtered:
        return {
            'hot_sectors': hot_sectors,
            'picks': [],
            'summary': '热点板块标的均被主力净卖出',
            'timestamp': datetime.now().isoformat(),
        }
    
    # ═══ Step 4: 评分（可用数据源：cache_daily + L2 + main_force）═══
    from core.five_dimension import calculate_five_dimension_score
    from core.database import get_conn as gc
    
    scored = []
    with gc() as conn:
        for c in filtered:
            code = c['code']
            five_dim = 0
            price = 0
            ma20 = 0
            
            # 尝试从 cache_daily 获取日线
            rows = conn.execute(
                "SELECT close FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 30",
                (code,)
            ).fetchall()
            
            if rows and len(rows) >= 5:
                closes = [r['close'] for r in rows if r['close']]
                if closes:
                    price = closes[0] or 0
                    ma5 = sum(closes[:5]) / min(5, len(closes))
                    ma10 = sum(closes[:10]) / min(10, len(closes)) if len(closes) >= 10 else ma5
                    ma20 = sum(closes[:20]) / min(20, len(closes)) if len(closes) >= 20 else ma10
                    score_result = calculate_five_dimension_score(
                        price=price, ma5=ma5, ma10=ma10, ma20=ma20,
                        net_mf=c.get('main_force_net', 0),
                        turnover=2, sector_change=c.get('sector_heat', 0) / 10,
                    )
                    # 100分制下的五维评分
                    five_dim = score_result.get('total', 0)
            
            # L2活跃度（从L2数据获取，这个对所有股票都可用）
            l2_data = conn.execute(
                "SELECT 0 as d, 0 as net"
            ).fetchone()
            from core.l2_pg import fetchone_dict
            l2_data = fetchone_dict(
                "SELECT COUNT(DISTINCT trade_date) AS d,"
                "SUM(buy_turnover_0+buy_turnover_1-sell_turnover_0-sell_turnover_1) AS net "
                "FROM l2_flow WHERE code=%s AND trade_date>=CURRENT_DATE-10",
                (code,),
            )
            l2_active = l2_data['d'] if l2_data else 0
            l2_net = (l2_data['net'] or 0) / 1000000 if l2_data else 0  # 分→万元
            
            scored.append({
                **c,
                'price': price,
                'ma20': round(ma20, 2),
                'five_dim_score': five_dim,
                'l2_active_days': l2_active,
                'l2_net': l2_net,
            })
    
    # ═══ Step 5: 综合评分排序 ═══
    # 适配100分制：综合分 = 五维评分(40%) + 主力记忆(30%) + 板块热度(30%)
    for s in scored:
        five = s.get('five_dim_score', 0) or 0
        mf = s.get('main_force_net', 0) or s.get('l2_net', 0) or 0
        # 主力记忆归一化到30分
        mf_normalized = min(abs(mf) / 10000 * 30, 30) if mf > 0 else 0
        # 板块热度归一化到30分
        heat = min(s.get('sector_heat', 0) / 100 * 30, 30)
        # 五维评分归一化到40分
        five_weight = min(five / 100 * 40, 40)
        
        s['composite_score'] = round(five_weight + mf_normalized + heat)
        s['reasons'] = []
        # 100分制下的阈值调整
        if five >= 70: s['reasons'].append(f'技术面强势({five}分)')
        elif five >= 50: s['reasons'].append(f'技术面良好({five}分)')
        if mf > 1000: s['reasons'].append(f'主力净流入{mf:.0f}万')
        if s.get('l2_active_days', 0) >= 8: s['reasons'].append('L2持续活跃')
        if s.get('sector_phase'): s['reasons'].append(f"板块{s['sector_phase']}")
        if s.get('role') == 'leader': s['reasons'].append('板块龙头')
    
    scored.sort(key=lambda x: -x['composite_score'])
    
    # ═══ Step 6: 每板块 Top2 ═══
    picks = []
    sector_counts = {}
    for s in scored:
        sector = s['sector']
        if sector_counts.get(sector, 0) >= top_n:
            continue
        sector_counts[sector] = sector_counts.get(sector, 0) + 1
        picks.append(s)
    
    # 添加名称
    from core.business_store import watchlist_name
    for p in picks:
        p['name'] = watchlist_name(p['code'], p['code'])
    
    # 摘要
    summary_parts = []
    seen_sectors = set()
    for p in picks:
        if p['sector'] not in seen_sectors:
            summary_parts.append(f"{p['sector']}:{p['name']}({p['composite_score']}分)")
            seen_sectors.add(p['sector'])
    
    return {
        'hot_sectors': hot_sectors,
        'picks': picks,
        'summary': ' | '.join(summary_parts[:5]) if summary_parts else '无推荐',
        'timestamp': datetime.now().isoformat(),
    }
