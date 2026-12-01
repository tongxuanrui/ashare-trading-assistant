# -*- coding: utf-8 -*-
"""
游资赛道扫描器 v1.0
与v5.2并行: 龙虎榜+人气+L2实时方向
用法:
    from core.yz_scanner import scan_yz
    signals = scan_yz()
    # 返回短期(1-2天)游资标的
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.tushare_proxy import get_proxy
import sqlite3
from datetime import datetime


def get_top_list(date=None):
    """龙虎榜净买数据 (自动回退最近交易日)"""
    pro = get_proxy()
    if date is None:
        date = datetime.now().strftime('%Y%m%d')
    # 尝试今天→昨天→前天
    from datetime import timedelta
    for offset in [0, 1, 2]:
        try_date = (datetime.now() - timedelta(days=offset)).strftime('%Y%m%d')
        try:
            tl = pro.top_list(trade_date=try_date)
            if tl is not None and len(tl) > 0:
                date = try_date
                break
        except:
            continue
    if tl is None or len(tl) == 0:
        return {}
    
    result = {}
    for _, r in tl.iterrows():
        code = str(r['ts_code'])[:6]
        result[code] = {
            'net_amount': float(r['net_amount']),  # 龙虎榜净买(元)
            'net_rate': float(r.get('net_rate', 0) or 0),
            'reason': str(r.get('reason', '')),
            'turnover': float(r.get('turnover_rate', 0) or 0),
            'l_buy': float(r.get('l_buy', 0) or 0),
            'l_sell': float(r.get('l_sell', 0) or 0),
            'pct_chg': float(r.get('pct_change', 0) or 0),
        }
    return result


def scan_yz(pool_only=True):
    """
    扫描游资标的
    返回: [{'code','name','score','signals',...}]
    """
    pro = get_proxy()
    db = sqlite3.connect('./data/openclaw.db', timeout=5)
    
    # 1. 龙虎榜
    lhb = get_top_list()
    
    # 2. 池内股票
    if pool_only:
        from core.business_store import active_watchlist_codes
        pool_codes = set(active_watchlist_codes())
    else:
        pool_codes = None
    
    results = []
    
    for code, data in lhb.items():
        if pool_codes and code not in pool_codes:
            continue
        
        net_yi = data['net_amount'] / 1e8  # 亿
        if net_yi < 0.3:  # 净买<3000万跳过
            continue
        
        # 查名字
        from core.business_store import watchlist_name
        name = watchlist_name(code, code)
        
        # 3. K线位置
        try:
            ts_code = f'{code}.{"SH" if code.startswith("6") else "SZ"}'
            df = pro.daily(ts_code=ts_code, limit=30)
            if df is not None and len(df) >= 20:
                df = df.sort_values('trade_date')
                closes = [float(r['close']) for _, r in df.iterrows()]
                latest = closes[-1]
                ma20 = sum(closes[-20:]) / 20
                pma20 = (latest - ma20) / ma20 * 100
                
                # RSI
                gains = [max(0, closes[i]-closes[i-1]) for i in range(1,len(closes))]
                losses = [max(0, closes[i-1]-closes[i]) for i in range(1,len(closes))]
                avg_g = sum(gains[-14:])/14
                avg_l = sum(losses[-14:])/14
                rsi = 100 - (100/(1+avg_g/max(0.001, avg_l)))
            else:
                pma20 = 0
                rsi = 50
                latest = 0
        except:
            pma20 = 0
            rsi = 50
            latest = 0
        
        # 4. 今日L2方向 (如果有MQTT数据)
        l2_buy_pct = 50
        try:
            td = datetime.now().strftime('%Y-%m-%d')
            from core.l2_pg import fetchone
            b = fetchone(
                "SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no>sell_no",
                (code, td))[0]
            s = fetchone(
                "SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=%s AND buy_no<sell_no",
                (code, td))[0]
            if b + s > 0:
                l2_buy_pct = b / (b + s) * 100
        except:
            pass
        
        # 5. 综合评分
        score = 0
        signals = []
        
        # 龙虎榜净买
        if net_yi > 5:
            score += 4
            signals.append(f'龙虎榜+{net_yi:.1f}亿')
        elif net_yi > 1:
            score += 3
            signals.append(f'龙虎榜+{net_yi:.1f}亿')
        else:
            score += 1
            signals.append(f'龙虎榜+{net_yi:.1f}亿')
        
        # MA位置 (游资票不追高)
        if pma20 > 30:
            score -= 2
            signals.append(f'MA+{pma20:.0f}%追高风险')
        elif pma20 > 15:
            score -= 1
            signals.append(f'MA+{pma20:.0f}%偏高')
        elif -5 < pma20 < 5:
            score += 2
            signals.append('MA贴线')
        
        # 今日L2方向
        if l2_buy_pct > 55:
            score += 2
            signals.append(f'盘中买{l2_buy_pct:.0f}%')
        elif l2_buy_pct > 52:
            score += 1
        
        # RSI
        if rsi > 80:
            score -= 1
        elif rsi < 30:
            score += 1
        
        results.append({
            'code': code,
            'name': name,
            'price': latest,
            'pma20': pma20,
            'net_amount': net_yi,
            'l2_buy_pct': l2_buy_pct,
            'rsi': rsi,
            'score': score,
            'signals': signals,
            'action': '短线博弈(1-2天) 止损3%' if score >= 5 else '观察' if score >= 3 else '不追'
        })
    
    results.sort(key=lambda r: r['score'], reverse=True)
    db.close()
    return results


if __name__ == '__main__':
    signals = scan_yz()
    print(f"游资赛道 ({len(signals)}只):\n")
    for s in signals[:10]:
        tag = '>>' if s['score'] >= 5 else '..' if s['score'] >= 3 else ''
        print(f"{s['code']} {s['name']:<10} {s['price']:.1f} MA{s['pma20']:+.0f}% LHB{s['net_amount']:+.1f}亿 sc{s['score']} {tag}")
        print(f"  {' | '.join(s['signals'])} -> {s['action']}")
