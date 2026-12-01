# -*- coding: utf-8 -*-
"""
动态止盈引擎 v1.0
三维度: 趋势方向 × 股性 × 板块CH
输入持仓信息, 输出动态止盈线
用法: from core.stop_profit_engine import compute_stop_profit
"""
import sys,io,os,json
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import date,timedelta
import sqlite3
from core.business_store import sector_for_stock, sector_codes

def compute_stop_profit(code: str, entry_price: float, qty: int = 1, db_path: str = None):
    """
    返回:
    {
        'trend': '上升'|'震荡'|'下跌',
        'personality': '活跃'|'温和'|'慢股',
        'sector_flow': '+流入'|'=平衡'|'-流出',
        'tiers': [
            {'pct': 3, 'price': xxx, 'action': '提止损至成本'},
            {'pct': 5, 'price': xxx, 'action': '提止损至+%'},
            ...
        ],
        'summary': '一句话建议'
    }
    """
    db = sqlite3.connect(db_path or './data/openclaw.db', timeout=10)
    result = {'code': code, 'entry': entry_price, 'qty': qty, 'tiers': []}

    # ═══════════ 维度1: 趋势方向 ═══════════
    try:
        from core.tushare_proxy import get_proxy
        pro = get_proxy()
        ts = f'{code}.SH' if code.startswith('6') else f'{code}.SZ'
        df = pro.daily(ts_code=ts, limit=60)
        if df is not None and len(df) >= 20:
            df = df.sort_values('trade_date')
            closes = [float(r['close']) for r in df.iterrows()] if hasattr(df,'iterrows') else [float(df.iloc[i]['close']) for i in range(len(df))]
            
            # MA20方向
            if hasattr(df,'iterrows'):
                closes = [float(r['close']) for _,r in df.iterrows()]
            ma20_now = sum(closes[-20:]) / 20
            ma20_5d_ago = sum(closes[-25:-5]) / 20
            ma20_slope = (ma20_now - ma20_5d_ago) / ma20_5d_ago * 100
            price_vs_ma20 = (closes[-1] - ma20_now) / ma20_now * 100
            
            if ma20_slope > 0.5 and price_vs_ma20 > -2:
                trend = '上升'
                base_tiers = [(5, '提止损至成本价', 0), (10, '提止损至+3%', 3), (15, '自由奔跑+移动止盈', 10)]
            elif ma20_slope < -0.5 or price_vs_ma20 < -3:
                trend = '下跌'
                base_tiers = [(3, '锁利走人不等', 0), (5, '卖半仓', 0), (8, '全清', 0)]
            else:
                trend = '震荡'
                base_tiers = [(3, '提止损至成本', 0), (6, '提止损至+2%', 2), (10, '自由奔跑', 6)]
        else:
            trend = '震荡'
            base_tiers = [(3, '提止损至成本', 0), (5, '提止损至+2%', 2), (8, '自由奔跑', 5)]
    except Exception as e:
        trend = '震荡'
        base_tiers = [(3, '提止损至成本', 0), (5, '提止损至+2%', 2), (8, '自由奔跑', 5)]

    result['trend'] = trend

    # ═══════════ 维度2: 股性 ═══════════
    try:
        tbl = 'ngts_tick' if code.startswith('6') else 'trans'
        col = 'Price*Volume' if code.startswith('6') else 'TradePrice*Volume'
        from youzi.micro.ch import query as chq
        
        # 近20天连涨概率
        rows = chq(f"""
            SELECT TradeDate, countIf(BuyNo>SellNo)*100.0/count() as buy_pct
            FROM {tbl}
            WHERE SecurityID='{code}' AND TradeDate>=addDays(today(),-30)
            GROUP BY TradeDate ORDER BY TradeDate
        """)
        
        up_days = 0
        if rows:
            prev_close = None
            for row in rows:
                if hasattr(row,'TradeDate'):
                    pass  # simplified
            # Simplified: use daily K-line data
            if df is not None and len(df) >= 20:
                if hasattr(df,'iterrows'):
                    closes_list = [float(r['close']) for _,r in df.iterrows()]
                up_days = sum(1 for i in range(1,min(21,len(closes_list))) if closes_list[-i] > closes_list[-i-1])
            up_ratio = up_days / max(1, min(20, len(closes)-1))
        else:
            up_ratio = 0.5
            
        if up_ratio > 0.6:
            personality = '活跃'
            # 放宽止盈 避免被震出去
            for i in range(len(base_tiers)):
                pct, action, stop = base_tiers[i]
                base_tiers[i] = (pct + 2, action, stop)
        elif up_ratio < 0.4:
            personality = '慢股'
            # 收紧止盈 涨了赶紧锁
            for i in range(len(base_tiers)):
                pct, action, stop = base_tiers[i]
                base_tiers[i] = (max(2, pct - 1), action, stop)
        else:
            personality = '温和'
    except:
        personality = '温和'
        up_ratio = 0.5

    result['personality'] = personality
    result['up_ratio_20d'] = round(up_ratio * 100)

    # ═══════════ 维度3: 板块CH ═══════════
    try:
        sector = sector_for_stock(code)
        
        if sector:
            codes = sector_codes(sector)
            sector_net = 0
            td = (date.today() - timedelta(days=1)).isoformat()
            for c in codes:
                t = 'ngts_tick' if c.startswith('6') else 'trans'
                cl = 'Price*Volume' if c.startswith('6') else 'TradePrice*TradeVolume'
                rows = chq(f"SELECT sumIf({cl},BuyNo>SellNo AND {cl}>=1000000)/1e8 - sumIf({cl},BuyNo<SellNo AND {cl}>=1000000)/1e8 FROM {t} WHERE SecurityID='{c}' AND TradeDate='{td}'")
                if rows and rows[0] and rows[0][0]:
                    sector_net += float(rows[0][0])
            
            if sector_net > 2:
                sector_flow = '+流入'
                # 板块强 持股多一天
                for i in range(len(base_tiers)):
                    pct, action, stop = base_tiers[i]
                    base_tiers[i] = (pct + 1, action, stop)
            elif sector_net < -2:
                sector_flow = '-流出'
                # 板块弱 收紧止盈
                for i in range(len(base_tiers)):
                    pct, action, stop = base_tiers[i]
                    base_tiers[i] = (max(2, pct - 1), action, stop)
            else:
                sector_flow = '=平衡'
        else:
            sector_flow = '未知板块'
    except:
        sector_flow = '未知'
        sector = None

    result['sector_flow'] = sector_flow
    result['sector'] = sector

    # ═══════════ 生成止盈线 ═══════════
    for pct, action, new_stop_pct in base_tiers:
        result['tiers'].append({
            'pct': pct,
            'price': round(entry_price * (1 + pct / 100), 2),
            'action': action,
            'stop_at': round(entry_price * (1 + new_stop_pct / 100), 2) if new_stop_pct > 0 else entry_price
        })

    # ═══════════ 一句话建议 ═══════════
    if trend == '上升' and sector_flow == '+流入':
        result['summary'] = f'趋势强+板块钱在 → 持股为主, 别被震出'
    elif trend == '下跌' or sector_flow == '-流出':
        result['summary'] = f'趋势弱/板块流出 → 有利润就锁, 不等大行情'
    elif personality == '活跃':
        result['summary'] = f'活跃股 → 放宽容忍, 防洗盘震出'
    else:
        result['summary'] = f'中性 → 按阶梯止盈执行'

    db.close()
    return result


def format_output(r: dict) -> str:
    """格式化输出"""
    lines = [
        f"\n{'='*40}",
        f"  {r['code']} 动态止盈方案",
        f"{'='*40}",
        f"  趋势: {r['trend']} | 股性: {r['personality']} | 板块: {r.get('sector','?')} {r['sector_flow']}",
        f"  成本: {r['entry']}",
        f"",
    ]
    for t in r['tiers']:
        lines.append(f"  +{t['pct']}% → {t['price']} | {t['action']} (新止损: {t['stop_at']})")
    lines.append(f"\n  📢 {r['summary']}")
    lines.append(f"{'='*40}\n")
    return '\n'.join(lines)


if __name__ == '__main__':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    # 测试: 鸣志电器 603728
    for code, entry in [('603728', 66.00), ('600206', 29.11)]:
        r = compute_stop_profit(code, entry)
        print(format_output(r))
