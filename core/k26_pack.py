"""
K2.6 标准数据包 — 每次分析前调用，输出精简准确的JSON
"""
import sys; sys.path.insert(0, '.')
from core.database import get_conn
import sqlite3, json
from datetime import datetime
from core.domain.main_force_tracker import get_stock_main_force_flow, get_main_force_memory
from core.domain.timing_strategies import check_timing_signals
from core.domain.sector_tracker import find_sector_for_stock, identify_cycle_phase
from core.domain.market_state import detect_market_state
from core.database import get_current_holdings
from core.l2_pg import fetchone


def pack_stock_data(code: str) -> str:
    """
    为K2.6生成标准分析数据包
    只包含做T决策需要的核心字段，无冗余
    """
    fc = code + ('.SZ' if code.startswith(('0','3')) else '.SH')
    
    # 1. 日K线（最近10天）
    with get_conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT trade_date,open,high,low,close,vol FROM cache_daily "
            "WHERE code=? ORDER BY trade_date DESC LIMIT 10", (fc,)
        ).fetchall()
        kline = [{"d": str(r['trade_date']), "o": r['open'], "h": r['high'],
                   "l": r['low'], "c": r['close'], "v": r['vol']} for r in reversed(rows)]
        
        # 2. L2今日数据（强制含B/S比）
        l2_b = fetchone(
            "SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='B'",
            (code, datetime.now().strftime('%Y-%m-%d'))
        )[0] or 0
        l2_s = fetchone(
            "SELECT COUNT(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND bs_flag='S'",
            (code, datetime.now().strftime('%Y-%m-%d'))
        )[0] or 0
        l2_count = l2_b + l2_s
        l2_bs_ratio = round(l2_b / max(1, l2_s), 2)
    
    # 3. 主力资金
    flow = get_stock_main_force_flow(code, 5)
    mem = get_main_force_memory(code)
    
    # 4. 择时信号
    timing = check_timing_signals(fc)
    
    # 5. 板块
    sector = find_sector_for_stock(code)
    phase = identify_cycle_phase(sector) if sector else {}
    
    # 6. 市场
    market = detect_market_state()
    
    # 7. 持仓
    holdings = get_current_holdings()
    held = code in [k.replace('.SH','').replace('.SZ','') for k in holdings.keys()]
    
    # -- 构建精简包 --
    pack = {
        "stock": code,
        "price": kline[-1]['c'] if kline else 0,
        "kline_10d": kline,
        "l2_today": l2_count,
        "l2_b": l2_b,
        "l2_s": l2_s,
        "l2_bs_ratio": l2_bs_ratio,  # >1偏买 <1偏卖 强制字段
        "flow_5d": [{"d": d['date'], "net_w": d['net_wan']} for d in flow.get('daily_flows', [])],
        "mem_score": mem.get('memory_score', 0),
        "timing": {k: v['signal'] for k, v in timing.items() if isinstance(v, dict)},
        "sector": sector or "?",
        "phase": phase.get('label', '?'),
        "market": market['label'],
        "held": held,
        "holdings_count": len(holdings),
    }
    
    # 校验关键字段
    if pack['price'] <= 0:
        pack['price'] = kline[-2]['c'] if len(kline) >= 2 else 0  # 降级用昨日收盘
    
    return json.dumps(pack, ensure_ascii=False, indent=2)


# 自测
if __name__ == '__main__':
    print(pack_stock_data('600595'))
