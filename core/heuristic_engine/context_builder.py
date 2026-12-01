# -*- coding: utf-8 -*-
"""
股性规则引擎 - 上下文构建器 (v2 修正版 2026-06-06)

从现有模块组装 ctx, 只读不改现有模块。

v2 修正(对照 SPEC §6 风险表 + 验收发现的 BUG-1/2/3):
  1. 缺数据填 None(不再填 0/默认值)  → 让 engine 的 on_missing 降级真正生效
  2. l2_order_ratio 用 l2_query.get_l2_order(委托比);
     l2_trans_ratio 用 get_l2_trans 的"金额"比(不再用笔数比)
  3. sector_phase 用 identify_cycle_phase 的英文 phase(decline/startup/...)，
     不再用 get_sector_heat_ranking 的中文 label(此前字段名+值双重不匹配→恒 unknown)
  4. 修正主力记忆 import 路径: core.domain.main_force_tracker(此前 core.main_force_tracker 报错被吞)
  5. 新增 ma20 / ma20_bias / rsi14 / resonance_count → 支撑 K12 三维共振规则
"""
import sqlite3
from datetime import datetime
from typing import Dict, List, Optional

DB_PATH = './data/openclaw.db'

# 大盘/市场状态轻量缓存(同一分钟复用, 避免每只票重复触发全市场计算)
_MKT_CACHE = {'minute': None, 'index_change': None, 'market_state': None}


def _calc_rsi(closes_chrono: List[float], period: int = 14) -> Optional[float]:
    """RSI(closes 为时间正序/从旧到新)。数据不足返回 None。"""
    if not closes_chrono or len(closes_chrono) < period + 1:
        return None
    seg = closes_chrono[-(period + 1):]
    gains = losses = 0.0
    for i in range(1, len(seg)):
        d = seg[i] - seg[i - 1]
        if d >= 0:
            gains += d
        else:
            losses += -d
    avg_gain = gains / period
    avg_loss = losses / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100 - 100 / (1 + rs), 1)


def _get_market(db, now: datetime):
    """大盘涨跌 + 市场状态(分钟级缓存)。缺失返回 (None, None)。"""
    minute = now.strftime('%Y-%m-%d %H:%M')
    if _MKT_CACHE['minute'] == minute:
        return _MKT_CACHE['index_change'], _MKT_CACHE['market_state']

    index_change = None
    market_state = None
    try:
        idx = db.execute(
            "SELECT close, pre_close FROM cache_daily WHERE code='000001.SH' "
            "ORDER BY trade_date DESC LIMIT 1"
        ).fetchone()
        if idx and idx['pre_close'] and idx['pre_close'] > 0:
            index_change = round((idx['close'] - idx['pre_close']) / idx['pre_close'] * 100, 2)
    except Exception:
        pass
    try:
        from core.domain.market_state import detect_market_state
        st = detect_market_state()
        if isinstance(st, dict):
            market_state = st.get('state')
    except Exception:
        pass

    _MKT_CACHE.update({'minute': minute, 'index_change': index_change, 'market_state': market_state})
    return index_change, market_state


def build_context(code: str, current_price: float, direction: str = '',
                  cost_price: float = 0, position_ts: str = '') -> Dict:
    """
    从现有数据源构建规则引擎所需上下文。

    缺失字段一律为 None(不是 0/默认值)，使 engine 的 on_missing 降级生效。
    必填项与时钟派生项(hour_minute/day_of_week)始终有值。
    """
    now = datetime.now()
    bare = code.replace('.SH', '').replace('.SZ', '')
    today = now.strftime('%Y-%m-%d')

    ctx = {
        # —— 必填 / 时钟派生(始终有值) ——
        'code': code,
        'name': '',
        'now_ts': now.isoformat(),
        'price': current_price if current_price and current_price > 0 else None,
        'direction': direction,
        'cost_price': cost_price or None,
        'position_ts': position_ts or None,
        'hour_minute': now.strftime('%H:%M'),
        'day_of_week': now.isoweekday(),
        # —— 行情/资金/板块: 缺失 = None ——
        'change_pct': None,
        'amp_5d': None,
        'vol_ratio': None,
        'ma20': None,
        'ma20_bias': None,
        'rsi14': None,
        'mf_memory_score': None,
        'sector_name': None,
        'sector_phase': None,
        'l2_order_ratio': None,
        'l2_trans_ratio': None,
        'index_change': None,
        'market_state': None,
        'reward_risk': None,        # 需 K2.6 给入场/目标/止损后再算, 暂 None(on_missing=skip)
        'resonance_count': None,
        'data_quality': {},
    }

    db = None
    try:
        db = sqlite3.connect(DB_PATH, timeout=5)
        db.row_factory = sqlite3.Row
    except Exception:
        ctx['data_quality']['db'] = False
        return ctx

    # --- 日线: 涨跌幅 / 振幅 / 量比 / MA20 / MA20偏离 / RSI14 ---
    try:
        rows = db.execute(
            "SELECT trade_date, high, low, close, pre_close, vol FROM cache_daily "
            "WHERE code=? ORDER BY trade_date DESC LIMIT 25", (code,)
        ).fetchall()
        if rows:
            latest = rows[0]
            px = current_price if current_price and current_price > 0 else latest['close']
            # 涨跌幅(现价 vs 昨收)
            if latest['pre_close'] and latest['pre_close'] > 0 and px:
                ctx['change_pct'] = round((px - latest['pre_close']) / latest['pre_close'] * 100, 2)
            # 5 日振幅
            amps = [(r['high'] - r['low']) / r['close'] * 100
                    for r in rows[:5] if r['close'] and r['close'] > 0]
            if amps:
                ctx['amp_5d'] = round(sum(amps) / len(amps), 1)
            # 量比 = 当日量 / 前5日均量
            if len(rows) >= 6:
                vols = [r['vol'] for r in rows[1:6] if r['vol']]
                if len(vols) == 5 and rows[0]['vol']:
                    avg5 = sum(vols) / 5
                    if avg5 > 0:
                        ctx['vol_ratio'] = round(rows[0]['vol'] / avg5, 2)
            # MA20 + 偏离
            closes_desc = [r['close'] for r in rows if r['close'] and r['close'] > 0]
            if len(closes_desc) >= 20:
                ma20 = sum(closes_desc[:20]) / 20
                ctx['ma20'] = round(ma20, 3)
                if ma20 > 0 and px:
                    ctx['ma20_bias'] = round((px - ma20) / ma20 * 100, 2)
            # RSI14(需时间正序)
            ctx['rsi14'] = _calc_rsi(list(reversed(closes_desc)), 14)
    except Exception:
        pass

    # --- 主力记忆(修正 import 路径) ---
    try:
        from core.domain.main_force_tracker import get_main_force_memory
        m = get_main_force_memory(code)
        if isinstance(m, dict) and m.get('memory_score') is not None:
            ctx['mf_memory_score'] = m['memory_score']
    except Exception:
        pass

    # --- 板块相位(英文 phase: startup/uptrend/climax/decline) ---
    try:
        from core.domain.sector_tracker import find_sector_for_stock, identify_cycle_phase
        sec = find_sector_for_stock(code)
        if sec:
            ctx['sector_name'] = sec
            ph = identify_cycle_phase(sec)
            if isinstance(ph, dict) and ph.get('phase'):
                ctx['sector_phase'] = ph['phase']
    except Exception:
        pass

    # --- L2 委托比(order) / 成交比(trans, 金额) ---
    try:
        from core.l2_query import get_l2_order, get_l2_trans
        o = get_l2_order(code, today)
        if o and o.get('bs_ratio') is not None and o.get('count'):
            ctx['l2_order_ratio'] = round(o['bs_ratio'], 2)
        t = get_l2_trans(code, today)
        if t and t.get('bs_ratio') is not None and t.get('count'):
            ctx['l2_trans_ratio'] = round(t['bs_ratio'], 2)
    except Exception:
        pass

    # --- 大盘涨跌 / 市场状态(分钟级缓存) ---
    try:
        ic, ms = _get_market(db, now)
        ctx['index_change'] = ic
        ctx['market_state'] = ms
    except Exception:
        pass

    try:
        db.close()
    except Exception:
        pass

    # --- K12 三维共振数: 技术 / 资金 / 板块(任一维有数据才给分, 全缺→None) ---
    tech_ok = (ctx['ma20_bias'] is not None and abs(ctx['ma20_bias']) < 3) or \
              (ctx['rsi14'] is not None and 40 <= ctx['rsi14'] <= 65)
    fund_ok = (ctx['l2_trans_ratio'] is not None and ctx['l2_trans_ratio'] > 1.0) or \
              (ctx['mf_memory_score'] is not None and ctx['mf_memory_score'] >= 30)
    sector_ok = ctx['sector_phase'] in ('startup', 'uptrend')
    if any(v is not None for v in [ctx['ma20_bias'], ctx['rsi14'], ctx['l2_trans_ratio'],
                                   ctx['mf_memory_score'], ctx['sector_phase']]):
        ctx['resonance_count'] = int(tech_ok) + int(fund_ok) + int(sector_ok)

    # --- 数据质量标记(真实可用性 = 非 None) ---
    for key in ['change_pct', 'amp_5d', 'vol_ratio', 'ma20', 'rsi14', 'mf_memory_score',
                'sector_phase', 'l2_order_ratio', 'l2_trans_ratio', 'index_change',
                'market_state', 'resonance_count']:
        ctx['data_quality'][key] = ctx[key] is not None

    return ctx


if __name__ == '__main__':
    # 冒烟测试: 验证缺数据时字段为 None 而非默认值(需真实 DB; 无 DB 时打印结构)
    import json
    c = build_context('600010.SH', 2.83, direction='buy_then_sell')
    print('字段缺失用 None 验证:')
    for k in ['l2_order_ratio', 'l2_trans_ratio', 'sector_phase', 'mf_memory_score',
              'ma20_bias', 'rsi14', 'index_change', 'resonance_count']:
        v = c.get(k)
        print(f'  {k:18} = {v}   ({"OK:None合理" if v is None else "有值"})')
    print('data_quality:', json.dumps(c['data_quality'], ensure_ascii=False))
