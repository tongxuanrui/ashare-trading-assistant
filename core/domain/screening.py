"""
筛选聚合服务 — 监控池建仓信号、多条件筛选

包装 database.py 的 watchlist + cache 函数，增加筛选业务逻辑。
"""

import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta

from core.database import (
    get_watchlist_codes,
    get_current_holdings,
    get_cached_daily,
    get_cached_moneyflow,
)

logger = logging.getLogger('domain.screening')


# 建仓信号类型
SIGNAL_BREAKOUT = 'breakout'        # 放量突破
SIGNAL_MA_SUPPORT = 'ma_support'    # 均线支撑
SIGNAL_OVERSOLD = 'oversold'        # 超跌反弹
SIGNAL_MONEYFLOW = 'moneyflow'      # 主力吸筹
SIGNAL_SECTOR_LEADER = 'sector_leader'  # 板块龙头


def screen_watchlist_opportunities(owner: str = 'default') -> Dict:
    """
    扫描监控池，返回建仓机会分级
    
    Returns:
        {
            'strong_buy': [...],    # 强烈建仓信号
            'watch': [...],         # 值得关注
            'hold': [...],          # 继续观察
            'scanned': int,         # 扫描总数
            'timestamp': str,
        }
    """
    watchlist = get_watchlist_codes()
    holdings = get_current_holdings(owner=owner)
    holding_codes = set(holdings.keys())
    
    # 排除已持仓的股票
    candidate_codes = [c for c in watchlist if c not in holding_codes]
    
    results = {
        'strong_buy': [],
        'watch': [],
        'hold': [],
        'scanned': len(candidate_codes),
        'timestamp': datetime.now().isoformat(),
    }
    
    for code in candidate_codes:
        signal = _analyze_single_stock(code)
        if signal is None:
            continue
        results[signal['level']].append(signal)
    
    return results


def _analyze_single_stock(code: str) -> Optional[Dict]:
    """
    单只股票建仓信号分析
    
    检查维度：
    1. 均线位置（MA20/MA60）
    2. 近期涨跌幅
    3. 成交量变化
    4. 主力资金流向
    
    Returns:
        {
            'code': str,
            'name': str,
            'level': 'strong_buy' | 'watch' | 'hold',
            'signals': [SIGNAL_*],
            'score': int,           # 0-100
            'reasons': [str],
            'risks': [str],
        }
    """
    # 获取日线缓存（最近30天）
    daily_data = get_cached_daily(code, days=30)
    if not daily_data or len(daily_data) < 5:
        return None
    
    # 获取资金流向（最近5天）
    moneyflow_data = get_cached_moneyflow(code, days=5)
    
    signals = []
    reasons = []
    risks = []
    score = 0
    
    # --- 检查1: 价格位置 vs MA20 ---
    latest = daily_data[-1] if daily_data else None
    if latest is None:
        return None
    
    close = latest.get('close', 0)
    
    # 简单计算MA20
    if len(daily_data) >= 20:
        closes_20 = [d.get('close', 0) for d in daily_data[-20:]]
        ma20 = sum(closes_20) / len(closes_20) if closes_20 else 0
    else:
        closes_all = [d.get('close', 0) for d in daily_data]
        ma20 = sum(closes_all) / len(closes_all) if closes_all else 0
    
    if ma20 > 0:
        pct_from_ma20 = (close - ma20) / ma20 * 100
        
        if -2 <= pct_from_ma20 <= 2:
            signals.append(SIGNAL_MA_SUPPORT)
            reasons.append(f"股价在MA20附近({pct_from_ma20:+.1f}%)，技术支撑位")
            score += 25
        elif pct_from_ma20 < -5:
            signals.append(SIGNAL_OVERSOLD)
            reasons.append(f"股价低于MA20 {abs(pct_from_ma20):.1f}%，超跌")
            score += 20
            risks.append(f"下跌趋势，需等企稳信号")
        elif pct_from_ma20 > 5:
            risks.append(f"股价高于MA20 {pct_from_ma20:.1f}%，追高风险")
    
    # --- 检查2: 近期涨跌幅 ---
    if len(daily_data) >= 3:
        prev_close = daily_data[-4].get('close', close) if len(daily_data) >= 4 else daily_data[0].get('close', close)
        pct_3d = (close - prev_close) / prev_close * 100 if prev_close else 0
        
        if pct_3d < -8:
            signals.append(SIGNAL_OVERSOLD)
            reasons.append(f"近3日跌{pct_3d:.1f}%，超跌反弹机会")
            score += 15
            risks.append("可能继续下跌")
        elif 1 <= pct_3d <= 5:
            reasons.append(f"近3日涨{pct_3d:.1f}%，温和上涨")
            score += 10
        elif pct_3d > 8:
            risks.append(f"近3日已涨{pct_3d:.1f}%，短期过热")
    
    # --- 检查3: 成交量 ---
    if len(daily_data) >= 6:
        recent_vol = [d.get('vol', 0) or d.get('volume', 0) for d in daily_data[-6:-1]]
        today_vol = latest.get('vol', 0) or latest.get('volume', 0)
        avg_vol = sum(recent_vol) / len(recent_vol) if recent_vol else 0
        
        if avg_vol > 0 and today_vol > avg_vol * 1.5:
            signals.append(SIGNAL_BREAKOUT)
            reasons.append(f"放量{today_vol/avg_vol:.1f}倍，活跃度提升")
            score += 20
    
    # --- 检查4: 主力资金 ---
    if moneyflow_data:
        total_net = sum(
            m.get('net_amount_main', 0) or 
            m.get('net_mf_amount', 0) or 0
            for m in moneyflow_data
        )
        if total_net > 50_000_000:  # 5000万
            signals.append(SIGNAL_MONEYFLOW)
            reasons.append(f"近5日主力净流入{total_net/10000:.0f}万")
            score += 20
        elif total_net < -50_000_000:
            risks.append(f"近5日主力净流出{abs(total_net)/10000:.0f}万")
    
    # --- 定级 ---
    if score >= 50 and len(signals) >= 2:
        level = 'strong_buy'
    elif score >= 30:
        level = 'watch'
    else:
        level = 'hold'
    
    return {
        'code': code,
        'name': latest.get('name', '?'),
        'close': close,
        'ma20': round(ma20, 2) if ma20 else None,
        'level': level,
        'signals': signals,
        'score': min(score, 100),
        'reasons': reasons,
        'risks': risks,
    }


def check_build_signal(code: str) -> Optional[Dict]:
    """单只股票快速信号检查"""
    return _analyze_single_stock(code)


def rank_candidates(candidates: List[Dict]) -> List[Dict]:
    """按信号强度排序"""
    return sorted(candidates, key=lambda x: x.get('score', 0), reverse=True)
