"""
参数敏感性分析器 — 不改策略，只分析鲁棒性

基于 backtest-expert 方法论：
  找"稳定区间"而非"最优参数"
  策略应该在参数变化时仍能盈利
"""

import logging
from typing import Dict, List, Tuple
from datetime import datetime, timedelta
from core.database import get_conn

logger = logging.getLogger('backtest.sensitivity')


def analyze_parameter_sensitivity(
    stock_code: str,
    base_pct: float = -3.0,       # 基准急跌阈值
    base_volume_ratio: float = 1.5,  # 基准量比
    base_hold_minutes: int = 60,    # 基准持仓时间
    lookback_days: int = 90,
) -> Dict:
    """
    分析做T策略的参数鲁棒性
    
    测试不同的急跌阈值、量比、持仓时间组合，
    看在哪些参数范围内策略能稳定盈利
    
    Returns:
        {
            'stock': str,
            'param_tested': str,
            'stable_range': str,     # "2.5%-4.0%"
            'unstable_points': [...], # 参数在哪些点失效
            'recommendation': str,
        }
    """
    with get_conn() as conn:
        # 获取历史日线数据
        rows = conn.execute("""
            SELECT trade_date, open, close, high, low, pre_close, vol
            FROM cache_daily
            WHERE code = ? 
              AND trade_date >= date('now', ?)
            ORDER BY trade_date DESC
        """, (stock_code, f'-{lookback_days} days')).fetchall()
    
    if len(rows) < 30:
        return {'error': f'数据不足（{len(rows)}天，需要≥30天）', 'stock': stock_code}
    
    results = []
    
    # 测试参数组合
    pct_range = [p / 10 for p in range(-60, -10, 5)]  # -6.0, -5.5, ..., -1.0
    vol_range = [v / 10 for v in range(5, 40, 5)]       # 0.5, 1.0, ..., 3.5
    hold_range = [30, 45, 60, 90, 120]                   # 分钟
    
    for pct_threshold in pct_range:
        for vol_ratio in vol_range:
            wins = 0
            losses = 0
            total_return = 0
            
            for i in range(1, len(rows) - 1):
                today = rows[i]
                yesterday = rows[i + 1]
                
                # 模拟：今天是否触发急跌信号
                open_price = today['open'] or 0
                pre_close = (yesterday['pre_close'] if yesterday['pre_close'] else (yesterday['close'] if yesterday['close'] else 0))
                if pre_close == 0:
                    continue
                
                change_pct = (open_price - pre_close) / pre_close * 100
                vol_change = (today['vol'] or 0) / (yesterday['vol'] or 1)
                
                # 检查是否触发
                if change_pct <= pct_threshold and vol_change >= vol_ratio:
                    # 模拟买入后持仓 hold_minutes 的反弹
                    day_low = today['low'] or open_price
                    day_high = today['high'] or open_price
                    day_close = today['close'] or open_price
                    
                    # 简化：假设在开盘买入，收盘卖出
                    entry = open_price
                    exit_price = day_close
                    
                    # 检查止损
                    stop_loss_price = entry * 1.05  # 5%止损
                    if day_low <= stop_loss_price:
                        exit_price = stop_loss_price
                    
                    trade_return = (exit_price - entry) / entry * 100
                    
                    if trade_return > 0:
                        wins += 1
                    else:
                        losses += 1
                    total_return += trade_return
            
            total_trades = wins + losses
            if total_trades >= 5:  # 至少5笔才算
                win_rate = wins / total_trades * 100
                avg_return = total_return / total_trades if total_trades else 0
                
                results.append({
                    'pct_threshold': round(pct_threshold, 1),
                    'vol_ratio': round(vol_ratio, 1),
                    'trades': total_trades,
                    'wins': wins,
                    'losses': losses,
                    'win_rate': round(win_rate, 1),
                    'avg_return': round(avg_return, 2),
                    'profitable': avg_return > 0,
                })
    
    if not results:
        return {'error': '参数组合过少，无法分析', 'stock': stock_code}
    
    # 分析：找到稳定盈利的参数区间
    profitable = [r for r in results if r['profitable'] and r['win_rate'] >= 40]
    
    if not profitable:
        return {
            'stock': stock_code,
            'total_tests': len(results),
            'profitable_combos': 0,
            'verdict': '❌ 该策略在此股票上未找到盈利参数组合',
            'recommendation': '建议放弃该策略或更换标的',
        }
    
    # 计算稳定区间
    pcts = [r['pct_threshold'] for r in profitable]
    vols = [r['vol_ratio'] for r in profitable]
    
    # 找到"稳定盈利"的核心区间
    if len(pcts) >= 3:
        stable_pct = f"{min(pcts):.1f}% ~ {max(pcts):.1f}%"
    else:
        stable_pct = f"{pcts[0]:.1f}% (样本不足)"
    
    # 基准参数是否在盈利区
    base_profitable = any(
        r['pct_threshold'] == base_pct and round(r['vol_ratio'], 1) == base_volume_ratio
        for r in profitable
    )
    
    win_rates = [r['win_rate'] for r in profitable]
    
    return {
        'stock': stock_code,
        'total_tests': len(results),
        'profitable_combos': len(profitable),
        'stable_pct_range': stable_pct,
        'stable_vol_range': f"{min(vols):.1f}x ~ {max(vols):.1f}x",
        'avg_win_rate': round(sum(win_rates) / len(win_rates), 1) if win_rates else 0,
        'best_win_rate': round(max(win_rates), 1) if win_rates else 0,
        'base_params_profitable': base_profitable,
        'verdict': (
            f"✅ 策略稳定，急跌阈值在{stable_pct}内有效，"
            f"平均胜率{sum(win_rates)/len(win_rates):.0f}%"
        ),
        'recommendation': (
            "参数区间宽，策略鲁棒性强，可以继续使用"
            if len(profitable) > len(results) * 0.3
            else "参数区间窄，建议缩小使用范围或观察更多数据"
        ),
    }


def batch_analyze_watchlist() -> Dict:
    """批量分析监控池所有股票的策略鲁棒性"""
    from core.database import get_watchlist_codes
    
    codes = get_watchlist_codes()
    results = {}
    summary = {'robust': [], 'fragile': [], 'failed': []}
    
    for code in codes:
        r = analyze_parameter_sensitivity(code)
        results[code] = r
        
        if 'verdict' not in r:
            continue
        
        if '✅' in r['verdict']:
            summary['robust'].append(code)
        elif '❌' in r['verdict']:
            summary['failed'].append(code)
        else:
            summary['fragile'].append(code)
    
    return {
        'results': results,
        'summary': summary,
        'scanned': len(codes),
    }
