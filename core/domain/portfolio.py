"""
持仓聚合服务 — 持仓查询、盈亏计算、仓位建议

包装 database.py 的持仓函数，增加业务逻辑。
所有对外接口保持与 database.py 兼容。
"""

import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime

from core.database import (
    get_current_holdings,
    get_holding_history,
    get_all_current_holdings,
    add_holding,
)

logger = logging.getLogger('domain.portfolio')


def get_portfolio_summary(owner: str = 'default') -> Dict:
    """
    获取持仓汇总（含盈亏计算）
    
    Returns:
        {
            'total_cost': float,       # 总成本
            'holdings': [              # 持仓列表
                {
                    'code': str,
                    'name': str,
                    'shares': int,
                    'cost_price': float,
                    'current_price': float or None,
                    'market_value': float or None,
                    'pnl': float or None,
                    'pnl_pct': float or None,
                    'weight': float,     # 占总仓位比例
                }
            ],
            'stock_count': int,
        }
    """
    holdings = get_current_holdings(owner=owner)
    
    if not holdings:
        return {'total_cost': 0, 'holdings': [], 'stock_count': 0}
    
    total_cost = 0
    result_holdings = []
    
    for code, info in holdings.items():
        shares = info.get('total_after', 0) or 0
        cost_price = info.get('cost_price', 0) or 0
        cost = shares * cost_price
        total_cost += cost
        
        result_holdings.append({
            'code': code,
            'name': info.get('name', '?'),
            'shares': shares,
            'cost_price': cost_price,
            'cost_value': cost,
            'current_price': None,  # 需要外部注入实时价格
            'market_value': None,
            'pnl': None,
            'pnl_pct': None,
            'weight': 0,
        })
    
    # 计算权重
    if total_cost > 0:
        for h in result_holdings:
            h['weight'] = round(h['cost_value'] / total_cost * 100, 1)
    
    return {
        'total_cost': round(total_cost, 2),
        'holdings': result_holdings,
        'stock_count': len(result_holdings),
    }


def get_holdings_with_prices(owner: str = 'default', prices: Dict[str, float] = None) -> List[Dict]:
    """
    获取持仓并计算实时盈亏
    
    Args:
        owner: 持仓人标识
        prices: {code: current_price} 实时价格字典，不传则不计算盈亏
    
    Returns:
        持仓列表，含实时市值和盈亏
    """
    summary = get_portfolio_summary(owner=owner)
    holdings = summary['holdings']
    
    if not prices:
        return holdings
    
    for h in holdings:
        code = h['code']
        if code in prices and prices[code]:
            h['current_price'] = prices[code]
            h['market_value'] = round(h['shares'] * prices[code], 2)
            h['pnl'] = round(h['market_value'] - h['cost_value'], 2)
            if h['cost_value'] > 0:
                h['pnl_pct'] = round(h['pnl'] / h['cost_value'] * 100, 2)
    
    return holdings


def check_position_limit(new_code: str, new_amount: float, total_capital: float,
                         owner: str = 'default', max_single_pct: float = 30) -> Tuple[bool, str]:
    """
    检查仓位限制
    
    Args:
        new_code: 新买入股票代码
        new_amount: 新买入金额
        total_capital: 总资金
        max_single_pct: 单票最大仓位比例
    
    Returns:
        (是否通过, 原因说明)
    """
    summary = get_portfolio_summary(owner=owner)
    existing = summary['total_cost']
    
    # 检查单票上限
    single_pct = (new_amount / total_capital) * 100 if total_capital > 0 else 0
    if single_pct > max_single_pct:
        return False, f"单票仓位{single_pct:.1f}%超过上限{max_single_pct}%"
    
    # 检查总仓位
    total_after = existing + new_amount
    total_pct = (total_after / total_capital) * 100 if total_capital > 0 else 0
    if total_pct > 80:
        return False, f"总仓位将达{total_pct:.1f}%，超出可用资金"
    
    return True, f"仓位检查通过 (单票{single_pct:.1f}%, 总仓{total_pct:.1f}%)"


def record_trade(code: str, name: str, action: str, quantity: int, price: float,
                 cost_price: float = None, reason: str = '', owner: str = 'default') -> bool:
    """
    记录交易（封装 add_holding，增加校验）
    """
    if action not in ('buy', 'sell', 'update'):
        logger.error(f"Invalid action: {action}")
        return False
    
    if quantity <= 0:
        logger.error(f"Invalid quantity: {quantity}")
        return False
    
    if price <= 0:
        logger.error(f"Invalid price: {price}")
        return False
    
    try:
        add_holding(
            code=code,
            name=name,
            action=action,
            quantity=quantity,
            price=price,
            cost_price=cost_price,
            reason=reason,
            owner=owner,
        )
        logger.info(f"Trade recorded: {action} {name}({code}) {quantity}shares @{price}")
        return True
    except Exception as e:
        logger.error(f"Failed to record trade: {e}")
        return False
