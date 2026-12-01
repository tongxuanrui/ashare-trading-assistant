# -*- coding: utf-8 -*-
"""
做T决策中枢 (T-Decision Orchestrator) v0.1
批次一: aggregate骨架 + 筹码支撑位算法 + 择时consensus
独立模块, 只读现有模块
"""
import os, sys, sqlite3
from typing import Dict, Tuple, Optional

DB_PATH = './data/openclaw.db'

# ===========================
# 4.1 筹码支撑/压力位
# ===========================

def chip_support_resistance(code: str, current_price: float) -> Dict:
    """
    用筹码分布算真支撑/压力, 替代 min(low)
    """
    result = {'support': 0, 'resistance': 0, 'chip_available': False, 'method': 'min_low'}
    
    try:
        from core.chip_analysis import analyze_chip_distribution
        chip = analyze_chip_distribution(code)
        if not chip or not chip.get('available'):
            return _fallback_support(code, current_price, result)
        
        result['chip_available'] = True
        result['chip_peak'] = chip.get('peak_price', 0)
        result['profit_ratio'] = chip.get('profit_ratio', 0)
        
        # 支撑: 筹码密集区下沿, 先查下方高峰
        peaks = chip.get('peaks', [])
        below_peaks = [p['price'] for p in peaks if p['price'] < current_price]
        dense_50 = chip.get('dense_range_50', {})
        dense_low = dense_50.get('low', 0)
        
        if below_peaks:
            result['support'] = max(below_peaks)
            result['method'] = 'chip_peak_below'
        elif dense_low > 0:
            result['support'] = dense_low
            result['method'] = 'chip_dense_50'
        
        # 压力: 筹码密集区上沿
        above_peaks = [p['price'] for p in peaks if p['price'] > current_price]
        dense_high = dense_50.get('high', 0)
        
        if above_peaks:
            result['resistance'] = min(above_peaks)
        elif dense_high > 0:
            result['resistance'] = dense_high
        else:
            result['resistance'] = current_price * 1.05
        
        # 若现价>90%筹码->上方无压力
        cost_90 = chip.get('cost_range_90', {})
        if current_price > cost_90.get('high', 0):
            result['resistance'] = current_price * 1.05
            result['method'] += '+无套牢压力'
        
    except Exception:
        return _fallback_support(code, current_price, result)
    
    # 兜底
    if result['support'] <= 0:
        result = _fallback_support(code, current_price, result)
    
    return result

def _fallback_support(code: str, current_price: float, result: Dict) -> Dict:
    """筹码不可用→回退min(low)并标记降级"""
    try:
        db = sqlite3.connect(DB_PATH, timeout=5)
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT low, high FROM cache_daily WHERE code=? ORDER BY trade_date DESC LIMIT 20",
                          (code,)).fetchall()
        db.close()
        if rows:
            result['support'] = min(r['low'] for r in rows)
            result['resistance'] = max(r['high'] for r in rows)
            result['method'] = 'min_low(FALLBACK)'
    except: pass
    
    if result['support'] <= 0:
        result['support'] = current_price * 0.92
        result['resistance'] = current_price * 1.08
    
    result['chip_available'] = False
    return result


# ===========================
# 4.3 择时consensus加权投票
# ===========================

def timing_consensus(signals: Dict) -> Dict:
    """
    4择时信号加权投票 → buy/sell/hold
    权重: support(2.0) turtle(2.0) bollinger(1.5) rsi(1.0)
    """
    weights = {
        'support': 2.0,
        'turtle': 2.0,
        'bollinger': 1.5,
        'rsi': 1.0,
    }
    
    score_buy = 0.0
    score_sell = 0.0
    
    for sig_name, sig_val in (signals or {}).items():
        w = weights.get(sig_name, 1.0)
        if sig_val == 'buy':
            score_buy += w
        elif sig_val == 'sell':
            score_sell += w
    
    diff = score_buy - score_sell
    
    if diff >= 3.0:
        consensus = 'buy'
        strength = 'strong' if diff >= 5 else 'medium'
    elif diff <= -3.0:
        consensus = 'sell'
        strength = 'strong' if diff <= -5 else 'medium'
    else:
        consensus = 'hold'
        strength = 'weak'
    
    return {
        'consensus': consensus,
        'strength': strength,
        'score_buy': score_buy,
        'score_sell': score_sell,
        'diff': diff,
    }


# ===========================
# 5.1 aggregate: 组装因子包
# ===========================

def aggregate(code: str, current_price: float = 0) -> Dict:
    """
    聚合所有股性零件 → 统一因子包
    """
    if current_price <= 0:
        try:
            db = sqlite3.connect(DB_PATH, timeout=5)
            r = db.execute("SELECT close FROM rt_k_cache WHERE code=? ORDER BY ts DESC LIMIT 1",
                          (code,)).fetchone()
            db.close()
            current_price = r[0] if r else 0
        except: pass
    
    pack = {
        'code': code,
        'price': current_price,
        'confidence_mult': 1.0,
    }
    
    # 筹码支撑位
    try:
        chip = chip_support_resistance(code, current_price)
        pack['chip_support'] = round(chip['support'], 2)
        pack['chip_resist'] = round(chip['resistance'], 2)
        pack['chip_method'] = chip.get('method', 'fallback')
        if not chip.get('chip_available'):
            pack['confidence_mult'] *= 0.85
    except:
        pack['chip_support'] = round(current_price * 0.92, 2)
        pack['chip_resist'] = round(current_price * 1.08, 2)
        pack['chip_method'] = 'error_fallback'
        pack['confidence_mult'] *= 0.7
    
    return pack
