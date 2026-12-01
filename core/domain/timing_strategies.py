"""
择时策略 — 基于 KHunter 参考实现

4种择时信号，不改现有选股逻辑，独立调用。
布林带 / RSI / 支撑位 / 海龟(ATR)

用法: from core.domain.timing_strategies import check_timing_signals
"""

import logging
from typing import Dict, List, Optional, Tuple
from core.database import get_conn

logger = logging.getLogger('domain.timing')


def check_timing_signals(code: str) -> Dict:
    """
    综合择时检查 — 一次调用返回4种信号
    
    Returns:
        {
            'bollinger': {'signal': 'buy'/'sell'/'hold', 'note': str},
            'rsi': {...},
            'support': {...},
            'turtle': {...},
            'consensus': str,  # 多空共识
        }
    """
    # 获取日线数据
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT close, high, low FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 30",
            (code,)
        ).fetchall()
    
    if len(rows) < 20:
        return {'error': '数据不足', 'code': code}
    
    closes = [r['close'] for r in reversed(rows) if r['close']]
    highs = [r['high'] for r in reversed(rows) if r['high']]
    lows = [r['low'] for r in reversed(rows) if r['low']]
    
    if len(closes) < 20:
        return {'error': '有效数据不足', 'code': code}
    
    current_price = closes[-1]
    
    return {
        'bollinger': _bollinger_signal(closes, current_price),
        'rsi': _rsi_signal(closes),
        'support': _support_signal(closes, highs, lows, current_price),
        'turtle': _turtle_signal(closes, highs, lows, current_price),
        'current_price': current_price,
        'code': code,
    }


def _bollinger_signal(closes: List[float], current: float) -> Dict:
    """布林带策略 — 震荡行情判断买卖时机"""
    import math
    
    n = min(20, len(closes))
    period = closes[-n:]
    ma = sum(period) / n
    
    # 标准差
    variance = sum((x - ma) ** 2 for x in period) / n
    std = math.sqrt(variance)
    
    upper = ma + 2 * std
    lower = ma - 2 * std
    
    if current <= lower:
        return {
            'signal': 'buy',
            'strength': 'strong' if current < lower * 0.98 else 'medium',
            'note': f'触及布林下轨({lower:.2f})，超卖反弹概率高',
            'ma': round(ma, 2),
            'upper': round(upper, 2),
            'lower': round(lower, 2),
        }
    elif current >= upper:
        return {
            'signal': 'sell',
            'strength': 'strong' if current > upper * 1.02 else 'medium',
            'note': f'触及布林上轨({upper:.2f})，超买回落概率高',
            'ma': round(ma, 2),
            'upper': round(upper, 2),
            'lower': round(lower, 2),
        }
    else:
        # 在轨道内，看带宽
        bandwidth = (upper - lower) / ma * 100
        if bandwidth < 10:
            return {
                'signal': 'hold',
                'strength': 'weak',
                'note': f'布林收窄(带宽{bandwidth:.1f}%)，即将变盘',
                'ma': round(ma, 2),
                'upper': round(upper, 2),
                'lower': round(lower, 2),
            }
        return {
            'signal': 'hold',
            'strength': 'weak',
            'note': '布林中轨附近，无明确信号',
            'ma': round(ma, 2),
        }


def _rsi_signal(closes: List[float]) -> Dict:
    """RSI策略 — 超买超卖短线信号"""
    n = min(14, len(closes))
    period = closes[-n-1:]
    
    gains = 0
    losses = 0
    for i in range(1, len(period)):
        diff = period[i] - period[i-1]
        if diff > 0:
            gains += diff
        else:
            losses += abs(diff)
    
    avg_gain = gains / n
    avg_loss = losses / n
    
    if avg_loss == 0:
        rsi = 100
    else:
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
    
    rsi = round(rsi, 1)
    
    if rsi <= 25:
        return {'signal': 'buy', 'strength': 'strong', 'note': f'RSI={rsi}，严重超卖，反弹概率高'}
    elif rsi <= 35:
        return {'signal': 'buy', 'strength': 'medium', 'note': f'RSI={rsi}，超卖区域'}
    elif rsi >= 75:
        return {'signal': 'sell', 'strength': 'strong', 'note': f'RSI={rsi}，严重超买，回调概率高'}
    elif rsi >= 65:
        return {'signal': 'sell', 'strength': 'medium', 'note': f'RSI={rsi}，超买区域'}
    else:
        return {'signal': 'hold', 'strength': 'weak', 'note': f'RSI={rsi}，中性区域'}


def _support_signal(closes: List[float], highs: List[float], 
                     lows: List[float], current: float) -> Dict:
    """支撑位策略 — 波段操作点位"""
    # 找最近20天的支撑位（最低点）
    period_lows = lows[-20:]
    period_closes = closes[-20:]
    
    # 支撑位：最近20天最低点
    support = min(period_lows)
    
    # 压力位：最近20天最高点
    resistance = max(highs[-20:])
    
    # 距离支撑位的百分比
    dist_to_support = (current - support) / support * 100 if support > 0 else 0
    dist_to_resistance = (resistance - current) / current * 100 if current > 0 else 0
    
    if dist_to_support <= 3:
        return {
            'signal': 'buy',
            'strength': 'strong' if dist_to_support <= 1.5 else 'medium',
            'note': f'接近支撑位{support:.2f}(距离{dist_to_support:.1f}%)，可以低吸',
            'support': round(support, 2),
            'resistance': round(resistance, 2),
        }
    elif dist_to_resistance <= 3:
        return {
            'signal': 'sell',
            'strength': 'strong' if dist_to_resistance <= 1.5 else 'medium',
            'note': f'接近压力位{resistance:.2f}(距离{dist_to_resistance:.1f}%)，考虑高抛',
            'support': round(support, 2),
            'resistance': round(resistance, 2),
        }
    else:
        return {
            'signal': 'hold',
            'strength': 'weak',
            'note': f'支撑{support:.2f}→压力{resistance:.2f}，区间震荡',
            'support': round(support, 2),
            'resistance': round(resistance, 2),
        }


def _turtle_signal(closes: List[float], highs: List[float], lows: List[float],
                    current: float) -> Dict:
    """海龟策略 — 基于ATR的突破和仓位管理"""
    # 计算20日最高和10日最低
    high_20 = max(highs[-20:]) if len(highs) >= 20 else max(highs)
    low_10 = min(closes[-10:]) if len(closes) >= 10 else min(closes)
    
    # 简化ATR计算
    if len(closes) >= 15:
        tr_list = []
        for i in range(1, min(15, len(closes))):
            tr = max(
                highs[-i] - lows[-i],
                abs(highs[-i] - closes[-i-1]),
                abs(lows[-i] - closes[-i-1])
            )
            tr_list.append(tr)
        atr = sum(tr_list) / len(tr_list)
    else:
        atr = (high_20 - low_10) / 10
    
    # 海龟入场：突破20日高点
    if current >= high_20 * 0.99:
        stop_price = current - 2 * atr
        return {
            'signal': 'buy',
            'strength': 'strong' if current >= high_20 else 'medium',
            'note': f'突破20日高点{high_20:.2f}，海龟入场，止损{stop_price:.2f}(2ATR)',
            'atr': round(atr, 2),
            'stop_loss': round(stop_price, 2),
        }
    elif current <= low_10 * 1.01:
        return {
            'signal': 'sell',
            'strength': 'medium',
            'note': f'跌破10日低点{low_10:.2f}，海龟离场',
            'atr': round(atr, 2),
        }
    else:
        return {
            'signal': 'hold',
            'strength': 'weak',
            'note': f'海龟观望，突破{high_20:.2f}入场',
            'atr': round(atr, 2),
        }
