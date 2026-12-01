"""
市场状态过滤器 — 管住手，不在错误的时间交易

震荡市频繁交易 = 给券商打工
恐慌市重仓 = 送钱
狂热市追涨 = 接盘
"""

import logging
from typing import Dict, Optional
from datetime import datetime, date

from core.database import get_conn

logger = logging.getLogger('domain.market_state')

# 市场状态定义
STATE_TRENDING_UP = 'trending_up'     # 上涨趋势 → 可以积极
STATE_TRENDING_DOWN = 'trending_down' # 下跌趋势 → 谨慎
STATE_RANGE_BOUND = 'range_bound'     # 震荡 → 管住手
STATE_PANIC = 'panic'                 # 恐慌 → 不买，考虑减仓
STATE_EUPHORIA = 'euphoria'           # 狂热 → 只卖不买

STATE_LABELS = {
    STATE_TRENDING_UP: '上涨趋势',
    STATE_TRENDING_DOWN: '下跌趋势', 
    STATE_RANGE_BOUND: '震荡',
    STATE_PANIC: '恐慌',
    STATE_EUPHORIA: '狂热',
}

# 各状态下的交易建议
STATE_TRADING_RULES = {
    STATE_TRENDING_UP: {
        'max_daily_trades': 5,
        'can_chase': True,
        'position_size': 1.0,
        'advice': '单边上涨，回调做多，不逆势做空',
    },
    STATE_TRENDING_DOWN: {
        'max_daily_trades': 3,
        'can_chase': False,
        'position_size': 0.5,
        'advice': '单边下跌，反弹做空，不逆势抄底',
    },
    STATE_RANGE_BOUND: {
        'max_daily_trades': 8,
        'can_chase': False,
        'position_size': 1.0,
        'advice': '震荡市是做T黄金时段，急跌低吸+反弹高抛，每笔快进快出',
    },
    STATE_PANIC: {
        'max_daily_trades': 2,
        'can_chase': False,
        'position_size': 0.3,
        'advice': '恐慌市波动巨大，T+0机会多但风险高，轻仓快跑',
    },
    STATE_EUPHORIA: {
        'max_daily_trades': 3,
        'can_chase': False,
        'position_size': 0.5,
        'advice': '过热容易冲高回落，高抛为主少低吸',
    },
}


def detect_market_state() -> Dict:
    """
    检测当前市场状态
    
    判断依据:
    1. 监控池股票的涨跌分布
    2. L2资金流方向
    3. 涨跌幅集中度
    
    Returns:
        {
            'state': str,
            'label': str,
            'confidence': str,
            'signals': [str],
            'trading_rules': Dict,
        }
    """
    # 用主力追踪模块已有的优化查询
    from core.domain.main_force_tracker import get_watchlist_main_force
    
    flows = get_watchlist_main_force(days=5)
    
    if not flows:
        return _default_state("数据不足")
    
    if not flows:
        return _default_state("数据不足")
    
    # 分析资金流方向
    inflow_count = sum(1 for f in flows if f.get('total_net', 0) > 0)
    outflow_count = sum(1 for f in flows if f.get('total_net', 0) < 0)
    total = len(flows)
    
    inflow_pct = inflow_count / total * 100 if total > 0 else 0
    outflow_pct = outflow_count / total * 100 if total > 0 else 0
    
    signals = []
    
    # 判断状态
    if inflow_pct >= 70:
        state = STATE_TRENDING_UP
        signals.append(f"{inflow_pct:.0f}%股票主力净流入，市场偏多")
    elif outflow_pct >= 70:
        state = STATE_PANIC if outflow_pct >= 85 else STATE_TRENDING_DOWN
        signals.append(f"{outflow_pct:.0f}%股票主力净流出，市场偏空")
    elif abs(inflow_pct - outflow_pct) <= 20:
        state = STATE_RANGE_BOUND
        signals.append(f"资金方向分散({inflow_pct:.0f}% vs {outflow_pct:.0f}%)，典型震荡市")
    elif inflow_pct > outflow_pct:
        state = STATE_TRENDING_UP
        signals.append(f"资金偏多但不集中({inflow_pct:.0f}%)")
    else:
        state = STATE_TRENDING_DOWN
        signals.append(f"资金偏空({outflow_pct:.0f}%)")
    
    # 置信度
    if total >= 10:
        confidence = '高'
    elif total >= 5:
        confidence = '中'
    else:
        confidence = '低'
    
    return {
        'state': state,
        'label': STATE_LABELS.get(state, '未知'),
        'confidence': confidence,
        'signals': signals,
        'trading_rules': STATE_TRADING_RULES.get(state, {}),
        'checked_at': datetime.now().isoformat(),
        'stocks_analyzed': total,
        'inflow_pct': round(inflow_pct, 0),
        'outflow_pct': round(outflow_pct, 0),
    }


def _default_state(reason: str) -> Dict:
    return {
        'state': STATE_RANGE_BOUND,
        'label': '震荡(默认)',
        'confidence': '低',
        'signals': [reason],
        'trading_rules': STATE_TRADING_RULES[STATE_RANGE_BOUND],
        'checked_at': datetime.now().isoformat(),
        'stocks_analyzed': 0,
    }


def should_trade_today() -> Dict:
    """
    今天应该交易吗？
    
    Returns:
        {'can_trade': bool, 'reason': str, 'max_trades': int, 'advice': str}
    """
    state = detect_market_state()
    rules = state['trading_rules']
    
    # 检查今日已交易次数
    today_trades = _count_today_trades()
    
    max_trades = rules.get('max_daily_trades', 2)
    if today_trades >= max_trades:
        return {
            'can_trade': False,
            'reason': f"今日已操作{today_trades}次（上限{max_trades}次）",
            'max_trades': max_trades,
            'today_trades': today_trades,
            'advice': rules['advice'],
        }
    
    if rules.get('max_daily_trades', 1) == 0:
        return {
            'can_trade': False,
            'reason': f"当前{state['label']}，不建议开新仓",
            'max_trades': 0,
            'today_trades': today_trades,
            'advice': rules['advice'],
        }
    
    return {
        'can_trade': True,
        'reason': f"{state['label']}，可以交易（今日{today_trades}/{max_trades}次）",
        'max_trades': max_trades,
        'today_trades': today_trades,
        'advice': rules['advice'],
    }


def _count_today_trades() -> int:
    """统计今日操作次数"""
    today = date.today().isoformat()
    from core.l2_pg import fetchone
    row = fetchone(
        "SELECT COUNT(*) FROM holdings WHERE ts >= %s",
        (today,),
    )
    return int(row[0]) if row else 0


def get_market_guard_text() -> str:
    """生成市场状态一句话（用于心跳推送）"""
    state = detect_market_state()
    trade = should_trade_today()
    
    lines = [
        f"市场: {state['label']} ({state['inflow_pct']:.0f}%流入)",
        f"{'可以交易' if trade['can_trade'] else '管住手'}",
    ]
    if not trade['can_trade']:
        lines.append(trade['reason'])
    lines.append(state['trading_rules'].get('advice', ''))
    
    return ' | '.join(lines)
