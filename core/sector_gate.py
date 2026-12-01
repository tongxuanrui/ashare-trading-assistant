# -*- coding: utf-8 -*-
"""
板块门控 v1.0
检测池内板块资金流向反转，补充大盘门控的盲区
用法:
    from core.sector_gate import check_sector_flow
    alerts = check_sector_flow()
    # 返回退出/减仓/警告信号
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from youzi.micro.ch import query as ch_query
import json
from datetime import datetime

CACHE_FILE = './.sector_gate.json'


def get_pool_sectors():
    """获取池内所有板块及个股"""
    from core.business_store import active_pool_sector_map
    return active_pool_sector_map()


def check_sector_flow(force_refresh=False):
    """
    返回:
      alerts: [{sector, signal: EXIT/CAUTIOUS/NORMAL, reason, ch_30d, ch_7d}]
    """
    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r') as f:
                cached = json.load(f)
            if (datetime.now() - datetime.fromisoformat(cached['ts'])).seconds < 1800:
                return cached['alerts']
        except: pass

    sectors = get_pool_sectors()
    alerts = []

    for sec, stocks in sectors.items():
        if len(stocks) < 2:
            continue

        # CH 30天总和 + 近7天总和
        ch_30d = 0
        ch_7d = 0
        sample_count = 0

        for bare in stocks[:8]:  # 最多抽样8只
            try:
                # 沪市→ngts_tick(Price*Volume), 深市→trans(TradePrice*TradeVolume)
                if bare.startswith('6'):
                    tbl='ngts_tick';col='Price*Volume'
                else:
                    tbl='trans';col='TradePrice*TradeVolume'
                
                rows = ch_query(f"""
                    SELECT sumIf({col}, BuyNo>SellNo AND {col}>=1000000)/1e8
                         - sumIf({col}, BuyNo<SellNo AND {col}>=1000000)/1e8
                    FROM {tbl} WHERE SecurityID='{bare}' AND TradeDate>=addDays(today(),-30)
                """)
                ch_30d += rows[0][0] if rows and rows[0][0] else 0

                rows = ch_query(f"""
                    SELECT sumIf({col}, BuyNo>SellNo AND {col}>=1000000)/1e8
                         - sumIf({col}, BuyNo<SellNo AND {col}>=1000000)/1e8
                    FROM {tbl} WHERE SecurityID='{bare}' AND TradeDate>=addDays(today(),-7)
                """)
                ch_7d += rows[0][0] if rows and rows[0][0] else 0
                sample_count += 1
            except:
                pass

        if sample_count == 0:
            continue

        # 判断: 近7日vs30日趋势对比
        signal = 'NORMAL'
        reason = ''

        if ch_7d < -2 and ch_30d > 5:
            signal = 'EXIT'
            reason = f'30日累积+{ch_30d:.0f}亿但近7日出货-{abs(ch_7d):.0f}亿 资金反转!'
        elif ch_30d < 0 and ch_7d < 0:
            reason = f'30日持续流出{ch_30d:.0f}亿'
            if ch_30d < -3:
                signal = 'EXIT'
                reason += ' 建议清仓该板块'
            else:
                signal = 'CAUTIOUS'
        elif ch_7d < 0 and ch_30d > 0:
            signal = 'CAUTIOUS'
            reason = f'30日+{ch_30d:.0f}亿但7日微卖{ch_7d:.0f}亿 警惕退潮'
        elif ch_30d > 20:
            reason = f'机构重仓+{ch_30d:.0f}亿 强势板块'
        elif ch_30d > 0:
            reason = f'机构偏多+{ch_30d:.0f}亿'

        alerts.append({
            'sector': sec,
            'signal': signal,
            'reason': reason,
            'ch_30d': round(ch_30d, 1),
            'ch_7d': round(ch_7d, 1),
            'stocks': len(stocks)
        })

    # 排序: EXIT优先
    alerts.sort(key=lambda a: {'EXIT': 0, 'CAUTIOUS': 1, 'NORMAL': 2}[a['signal']])

    try:
        with open(CACHE_FILE, 'w') as f:
            json.dump({'alerts': alerts, 'ts': datetime.now().isoformat()}, f, ensure_ascii=False, default=str)
    except: pass

    return alerts


if __name__ == '__main__':
    alerts = check_sector_flow(force_refresh=True)
    print("板块资金门控:\n")
    for a in alerts:
        emoji = {'EXIT': '🔴', 'CAUTIOUS': '🟡', 'NORMAL': '✅'}[a['signal']]
        print(f"{emoji} {a['sector']:<10} {a['signal']:<10} {a['reason']}")
