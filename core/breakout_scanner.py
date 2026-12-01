"""
均线粘合+缩量横盘+L2蓄力 全池扫描
用于每日盘前/午间自动扫描潜在突破股
"""
import sys; sys.path.insert(0, '.')
from core.k26_engine import K26Analyzer
from core.realtime_api import get_price_now
import sqlite3
from core.l2_pg import fetchall

def scan_breakout_setup(codes: list) -> list:
    """扫描均线粘合+缩量横盘+L2蓄力的股票"""
    c = sqlite3.connect(str(DB_PATH))
    cur = c.cursor()
    results = []
    
    for code in codes:
        try:
            a = K26Analyzer(code)
            k10 = a.k10
            if len(k10) < 10: continue
            
            # 1. MA5/MA20粘合: 比值在±2%内
            ma_ratio = abs(a.ma5 - a.ma20) / a.ma20 if a.ma20 > 0 else 1
            ma_sticky = ma_ratio < 0.02
            
            # 2. 缩量横盘: 最近5日振幅<5%, 量缩
            recent5 = k10[-5:]
            highs = [k['high'] for k in recent5]
            lows = [k['low'] for k in recent5]
            range5 = (max(highs) - min(lows)) / min(lows) * 100 if min(lows) > 0 else 100
            tight_range = range5 < 8  # 5日振幅<8%
            
            # 量缩: 最近3日均量 < 前10日均量 * 0.8
            vols = [k.get('vol', k.get('volume', 0)) for k in k10 if k.get('vol', k.get('volume', 0))]
            if len(vols) >= 10:
                avg_vol_3 = sum(vols[-3:]) / 3
                avg_vol_10 = sum(vols) / 10
                vol_shrink = avg_vol_3 < avg_vol_10 * 0.85 if avg_vol_10 > 0 else False
            else:
                vol_shrink = False
            
            # 3. L2蓄力: 最近3日净流入
            l2_rows = fetchall("""SELECT trade_date,
                SUM(buy_turnover_0+buy_turnover_1-sell_turnover_0-sell_turnover_1)/1000000 as net
            FROM l2_flow WHERE code=%s
            GROUP BY trade_date ORDER BY trade_date DESC LIMIT 3""", (code,))
            l2_positive_days = sum(1 for r in l2_rows if r[1] > 0)
            l2_total = sum(r[1] for r in l2_rows)
            l2_accumulating = l2_positive_days >= 2 and l2_total > 10  # 至少2天净流入且总流入>10万
            
            # 综合评分
            score = 0
            signals = []
            if ma_sticky: score += 3; signals.append('均线粘合')
            if tight_range: score += 2; signals.append('窄幅横盘')
            if vol_shrink: score += 1; signals.append('缩量')
            if l2_accumulating: score += 3; signals.append(f'L2蓄力({l2_total:+.0f}w)')
            
            if score >= 5:  # 至少4分才推荐
                price = get_price_now(code)
                results.append({
                    'code': code,
                    'name': a.name if hasattr(a, 'name') else '',
                    'price': price['price'] if price else a.price,
                    'ma5': a.ma5,
                    'ma20': a.ma20,
                    'score': score,
                    'signals': ', '.join(signals),
                    'l2_total': l2_total,
                    'sector': a.sector,
                    'change_5d': a.change_5d,
                })
        except Exception as e:
            continue
    
    c.close()
    return sorted(results, key=lambda x: -x['score'])

if __name__ == '__main__':
    codes = ['000762','002261','002896','300170','600010','600206','600536','600595',
             '601899','603019','000938','002709','300339','600487','600111']
    results = scan_breakout_setup(codes)
    print(f"\n{'Code':<8} {'Price':>7} {'MA5':>7} {'MA20':>7} {'5d%':>6} {'Score':>5} {'L2':>8} {'Sector':<10}")
    print("-" * 75)
    for r in results:
        print(f"{r['code']:<8} {r['price']:>7.2f} {r['ma5']:>7.2f} {r['ma20']:>7.2f} {r['change_5d']:>+5.1f}% {r['score']:>5} {r['l2_total']:>+7.0f}w {r['sector']:<10}")
        print(f"  → {r['signals']}")
