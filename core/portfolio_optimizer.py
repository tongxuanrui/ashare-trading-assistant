"""组合层风控 — 相关性约束 + 资金曲线熔断 + 凯利仓位"""
from typing import Dict, List
import sqlite3, datetime
from core.business_store import sector_for_stock

DB = './data/openclaw.db'

def check_portfolio_risk(owner='default') -> dict:
    """检查组合级别风险,返回建议"""
    from core.l2_pg import fetchall
    holdings = fetchall(
        """SELECT code,name,total_after,cost_price
           FROM holdings WHERE owner=%s AND total_after<>0""",
        (owner,),
    )
    
    result = {
        'total_positions': len(holdings),
        'alerts': [],
        'warnings': [],
        'max_buy_pct': 100,
        'circuit': False,
    }
    
    if len(holdings) == 0:
        return result
    
    # 单票集中度
    for code, name, shares, cost in holdings:
        shares = int(shares)
        cost = float(cost)
        # 简化: 假设每只等权重,检查超3只
        if len(holdings) > 3:
            result['alerts'].append(f'持仓{len(holdings)}只>3只,建议集中')
            result['max_buy_pct'] = min(result['max_buy_pct'], 50)
    
    # 板块集中度
    sectors = {}
    for code, name, shares, cost in holdings:
        s = sector_for_stock(code)
        if s:
            sectors[s] = sectors.get(s, 0) + 1
    
    for sector, count in sectors.items():
        if count >= 2 and count / len(holdings) > 0.4:
            result['warnings'].append(f'{sector}板块{count}只,集中度{count/len(holdings)*100:.0f}%,注意板块共振风险')
            result['max_buy_pct'] = min(result['max_buy_pct'], 30)
    
    # 资金曲线检查(从paper_trading读取)
    try:
        from core.paper_trading import get_account
        acc = get_account(owner)
        mdd = acc.max_drawdown()
        pnl_pct = acc.pnl_pct()
        
        if mdd < -15:
            result['alerts'].append(f'模拟盘回撤{mdd}%>15%,强制空仓!')
            result['circuit'] = True
            result['max_buy_pct'] = 0
        elif mdd < -10:
            result['warnings'].append(f'模拟盘回撤{mdd}%>10%,仓位减半')
            result['max_buy_pct'] = min(result['max_buy_pct'], 50)
        
        # 连亏控制
        c3 = sqlite3.connect(DB)
        cur3 = c3.cursor()
        cur3.execute("""SELECT pnl FROM paper_trades WHERE account=? AND action='SELL' 
            ORDER BY created_at DESC LIMIT 3""", (owner,))
        pnls = [row[0] for row in cur3.fetchall() if row[0] is not None]
        c3.close()
        consecutive = 0
        for p in pnls:
            if p < 0: consecutive += 1
            else: break
        if consecutive >= 3:
            result['alerts'].append(f'模拟盘连亏{consecutive}笔,强制休息!')
            result['circuit'] = True
            result['max_buy_pct'] = 0
    except:
        pass  # 模拟盘不可用,跳过
    
    return result


def kelly_position(win_rate: float, avg_win_pct: float, avg_loss_pct: float) -> float:
    """半凯利仓位计算
    Args:
        win_rate: 胜率 (0-1)
        avg_win_pct: 平均盈利率% (如3.5表示3.5%)
        avg_loss_pct: 平均亏损率% (如2.0表示2.0%)
    Returns:
        建议仓位% (0-100)
    """
    if avg_loss_pct == 0:
        return 0
    b = avg_win_pct / avg_loss_pct  # 盈亏比
    p = win_rate
    q = 1 - p
    kelly = (b * p - q) / b if b > 0 else 0
    half_kelly = max(0, kelly * 0.5)
    return round(half_kelly * 100, 1)


if __name__ == '__main__':
    r = check_portfolio_risk()
    print('组合检查:', r)
    k = kelly_position(0.58, 3.5, 2.0)
    print(f'凯利仓位: {k}% (胜率58% 盈亏比1.75)')
