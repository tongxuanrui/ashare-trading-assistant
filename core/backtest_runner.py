# -*- coding: utf-8 -*-
"""
完整版v5.2 30天回测 — 含L2全维度(无情绪/板块简化)
"""
import sqlite3, sys, json
from datetime import datetime
from collections import defaultdict

sys.path.insert(0, '.')
from clickhouse_driver import Client

DB_PATH = './data/openclaw.db'
ch = Client(host='localhost', port=9000, user='hisdata127', password='', database='share')

def get_trading_dates(days=30):
    db = sqlite3.connect(DB_PATH)
    cur = db.execute("SELECT DISTINCT trade_date FROM cache_daily ORDER BY trade_date DESC LIMIT ?", (days+10,))
    dates = sorted([r[0] for r in cur.fetchall()])
    db.close()
    return dates[-days:]

def backtest_full(trade_date, pool_codes):
    """完整v5.2评分 — 历史数据版"""
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    results = []
    
    for nc in pool_codes:
        try:
            # K线
            cur = db.execute("""
                SELECT close, high, low, vol, amount FROM cache_daily 
                WHERE code=? AND trade_date <= ?
                ORDER BY trade_date ASC
            """, (nc, trade_date))
            daily = [dict(r) for r in cur.fetchall()]
            if len(daily) < 20: continue
            
            cls = [d['close'] for d in daily]
            close = cls[-1]; ma5=sum(cls[-5:])/5; ma10=sum(cls[-10:])/10
            ma20=sum(cls[-20:])/20; ma60=sum(cls[-60:])/60 if len(cls)>=60 else 0
            pma20=(close-ma20)/ma20*100
            
            # RSI Wilder
            if len(cls)>=15:
                c=cls[-15:]
                diffs=[c[i]-c[i-1] for i in range(1,len(c))]
                g0=sum(max(d,0) for d in diffs[:14])/14; l0=sum(max(-d,0) for d in diffs[:14])/14
                for d in diffs[14:]: g0=g0*13/14+max(d,0)/14; l0=l0*13/14+max(-d,0)/14
                rsi=100-100/(1+g0/max(0.01,l0))
            else: rsi=50
            
            # MACD
            macd_label=''; dif=dea=0
            if len(cls)>=35:
                c=cls[-35:]; e12=c[0]; e26=c[0]; difs=[]
                for i in range(1,len(c)):
                    e12=c[i]*2/13+e12*11/13; e26=c[i]*2/27+e26*25/27
                    difs.append(e12-e26)
                dif=difs[-1]; dea=difs[0]
                for d in difs[1:]: dea=d*2/10+dea*8/10
                if dif>0 and dea>0: macd_label='多头强势' if dif>dea else '多头回调'
                elif dif<0 and dea<0: macd_label='空头反弹' if dif>dea else '空头弱势'
                else: macd_label='零轴附近'
            
            # 振幅
            amps=[(d['high']-d['low'])/d['close']*100 for d in daily[-5:]]
            avg_amp=sum(amps)/5
            
            # 换手率估算
            amt = daily[-1].get('amount',0) or 0
            turnover = amt / 1e8
            
            # 今日涨跌
            pct_chg=0
            if len(daily)>=2:
                pct_chg=(daily[-1]['close']-daily[-2]['close'])/daily[-2]['close']*100
            
            # L2 ClickHouse
            l2_net=0; l2_big=0; l2_bs=0; has_l2=False
            try:
                bare = nc.replace('.SH','').replace('.SZ','')
                r = ch.execute(f"""
                    SELECT sumIf(TradePrice*TradeVolume, BuyNo>SellNo)-sumIf(TradePrice*TradeVolume, BuyNo<SellNo>) as net,
                           sumIf(TradePrice*TradeVolume, BuyNo>SellNo AND TradePrice*TradeVolume>=1e6)-sumIf(TradePrice*TradeVolume, BuyNo<SellNo AND TradePrice*TradeVolume>=1e6) as big,
                           countIf(BuyNo>SellNo)/greatest(countIf(BuyNo<SellNo),1) as bs
                    FROM trans WHERE SecurityID='{bare}' AND TradeDate='{trade_date}'
                """)
                if r and r[0][0]:
                    l2_net=float(r[0][0] or 0)
                    l2_big=float(r[0][1] or 0)
                    l2_bs=float(r[0][2] or 0)
                    has_l2 = abs(l2_net) > 10000 or abs(l2_big) > 1000
            except: pass
            
            # === 完整v5.2评分 ===
            scores={}
            
            # MA20+MA60 (18)
            if -2<=pma20<=2: scores['ma']=18
            elif -5<=pma20<-2: scores['ma']=15
            elif 2<pma20<=5: scores['ma']=13
            elif pma20<-5: scores['ma']=8
            elif pma20>10: scores['ma']=5
            else: scores['ma']=10
            if ma60>0 and close>ma60: scores['ma']=min(20,scores['ma']+3)
            
            # MACD (12)
            if '多头强势' in macd_label: scores['macd']=12
            elif '多头回调' in macd_label: scores['macd']=10
            elif '空头反弹' in macd_label: scores['macd']=7
            else: scores['macd']=4
            
            # L2 (15)
            if has_l2:
                if l2_net>5000 and l2_big>2000: scores['l2']=15
                elif l2_big>2000: scores['l2']=13
                elif l2_big>1000: scores['l2']=11
                elif l2_net>0: scores['l2']=9
                elif l2_net>-3000: scores['l2']=6
                else: scores['l2']=3
            else: scores['l2']=7
            
            # 振幅 (15)
            if avg_amp>=7: scores['amp']=15
            elif avg_amp>=5: scores['amp']=10
            elif avg_amp>=3: scores['amp']=7
            elif avg_amp>=2: scores['amp']=4
            else: scores['amp']=2
            
            # RSI (15) + 硬上限
            rsi_cap=100
            if 40<=rsi<=60: scores['rsi']=15
            elif 30<=rsi<40: scores['rsi']=11
            elif 60<rsi<=70: scores['rsi']=10
            elif 70<rsi<=75: scores['rsi']=7; rsi_cap=80
            elif 75<rsi<=80: scores['rsi']=3; rsi_cap=70
            elif rsi>80: scores['rsi']=0; rsi_cap=65
            elif rsi<25: scores['rsi']=2; rsi_cap=65
            else: scores['rsi']=8
            
            # 板块共振 (10) — 简化
            scores['sector']=6
            
            # 今日动量 (10)
            if 0.5<=pct_chg<=3: scores['mom']=10
            elif 3<pct_chg<=5: scores['mom']=8
            elif pct_chg>5 and l2_big>2000: scores['mom']=10
            elif pct_chg>5: scores['mom']=5
            elif pct_chg<-5: scores['mom']=3
            else: scores['mom']=7
            
            # 量价 (5)
            if turnover>8 and pct_chg>2: scores['vol']=5
            elif turnover>5: scores['vol']=4
            elif turnover>3: scores['vol']=3
            elif turnover>1: scores['vol']=2
            else: scores['vol']=1
            
            total=sum(scores.values())
            # 补偿机制: L2超强可补偿MA20偏离
            if l2_net > 20000 and pma20 < -5:
                total += 8  # L2+2亿补偿MA20弱
            if l2_net > 5000 and avg_amp > 8:
                total += 5  # L2强+振幅大
            # 连板龙头的RSI不被硬上限
            if pct_chg > 7 and l2_big > 2000 and avg_amp > 6:
                if rsi_cap < 100:
                    rsi_cap = min(100, rsi_cap + 15)
            if rsi_cap<100: total=min(total, rsi_cap)
            total=min(100,total)
            
            results.append({
                'code': nc, 'trade_date': trade_date,
                'close': close, 'pct_chg': round(pct_chg,2),
                'pma20': round(pma20,2), 'rsi': round(rsi,1),
                'macd': macd_label, 'l2_net': round(l2_net/1e4,0),
                'l2_big': round(l2_big/1e4,0), 'score': total,
                'scores': scores,
            })
        except Exception as e:
            pass
    
    db.close()
    results.sort(key=lambda x: x['score'], reverse=True)
    return results

# Run
dates = get_trading_dates(30)
from core.business_store import active_watchlist_codes
db = sqlite3.connect(DB_PATH)
pool = [r.replace('.SH','').replace('.SZ','') for r in active_watchlist_codes()]
pool = [c+('.SH' if c.startswith(('6','9')) else '.SZ') for c in pool]

print(f"完整v5.2回测: {dates[0]}~{dates[-1]} | {len(dates)}天 | {len(pool)}只\n")

all_picks = []
stats = {'total_green':0, 'wins':0, 'losses':0, 'total_return':0}
score_groups = defaultdict(lambda: {'total':0,'wins':0,'avg':0})

for i, td in enumerate(dates[:-1]):
    next_td = dates[i+1]
    picks = backtest_full(td, pool)
    greens = [p for p in picks if p['score'] >= 80]
    
    for g in greens:
        next_pct = db.execute("""
            SELECT (close - pre_close)/pre_close*100 FROM cache_daily 
            WHERE code=? AND trade_date=?
        """, (g['code'], next_td)).fetchone()
        
        if next_pct:
            result = float(next_pct[0])
            g['result_1d'] = round(result,2)
            stats['total_green']+=1; stats['total_return']+=result
            if result>0: stats['wins']+=1
            else: stats['losses']+=1
            
            # 按分数分组
            grp = f"{g['score']//5*5}"
            score_groups[grp]['total']+=1
            score_groups[grp]['avg']+=result
            if result>0: score_groups[grp]['wins']+=1
    
    g_cnt = len([p for p in picks if p['score'] >= 80])
    print(f"  {td}: {g_cnt} GREEN (共{len(picks)}有效)")

# Stats
print(f"\n{'='*60}")
print(f"完整v5.2 30天回测")
print(f"{'='*60}")
if stats['total_green']>0:
    wr=stats['wins']/stats['total_green']*100
    ar=stats['total_return']/stats['total_green']
    print(f"总GREEN: {stats['total_green']}次 | 胜率: {wr:.1f}% | 均收益: {ar:+.2f}%")
    
    print(f"\n按分数段:")
    for grp in sorted(score_groups.keys()):
        s=score_groups[grp]
        print(f"  {grp}分段: {s['total']}次 GREEN, 胜率{s['wins']/max(1,s['total'])*100:.0f}%, 均{s['avg']/max(1,s['total']):+.1f}%")

db.close()
ch.disconnect()
