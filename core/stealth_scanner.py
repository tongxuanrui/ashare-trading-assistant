# -*- coding: utf-8 -*-
"""CH低位吸筹扫描器 - 主力偷偷在买但价格没动的股"""
import sys,io;sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
from clickhouse_driver import Client
from datetime import date
import tushare,os,sqlite3

td='2026-07-21'
ch=Client('localhost',port=9000,user='hisdata127',password='',database='share',connect_timeout=15)
db=sqlite3.connect('./data/openclaw.db',timeout=10)
from core.business_store import active_watchlist_pairs
p=tushare.pro_api(os.environ['TUSHARE_TOKEN'])

# Target pool: 100 pool stocks + CH top 100
pool=active_watchlist_pairs()
chd=sqlite3.connect('./data/ch_discovery.db',timeout=5)
ch_top=chd.execute("SELECT code,name FROM candidate_rank WHERE run_id='20260716_082321' ORDER BY rank LIMIT 100").fetchall()
chd.close()

all_codes={}
for c,n in pool: all_codes[c]=n
for c,n in ch_top: all_codes.setdefault(c,n)

print(f'扫描 {len(all_codes)} 只...')

results=[]
for code,name in list(all_codes.items())[:300]:  # cap at 300
    try:
        # CH flow
        tbl='ngts_tick' if code[0]=='6' else 'trans'
        col='Price*Volume' if code[0]=='6' else 'TradePrice*TradeVolume'
        rows=ch.execute(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8, countIf(BuyNo>SellNo)*100.0/count() FROM {tbl} WHERE SecurityID='{code}' AND TradeDate='{td}'")
        if not rows or not rows[0] or rows[0][0] is None: continue
        net=float(rows[0][0])
        bp=float(rows[0][1] or 0)
        if net<0.1: continue  # skip net sellers
        
        # Price data
        try:
            rt=p.rt_k(ts_code=f'{code}.SH' if code[0]=='6' else f'{code}.SZ')
            row=list(rt.iterrows())[0][1]
            close=float(row['close']);pre=float(row['pre_close']);pct=(close-pre)/pre*100
        except:
            df=p.daily(ts_code=f'{code}.SH' if code[0]=='6' else f'{code}.SZ',start_date='20260601',end_date='20260721')
            if len(df)==0: continue
            df=df.sort_values('trade_date')
            closes=df['close'].values[-20:]
            close=closes[-1];pre=closes[-2];pct=(close-pre)/pre*100
        
        # MA20
        df2=p.daily(ts_code=f'{code}.SH' if code[0]=='6' else f'{code}.SZ',start_date='20260601',end_date='20260721').sort_values('trade_date')
        if len(df2)<20: continue
        closes=df2['close'].values[-20:]
        ma20=sum(closes)/20
        dev=(close-ma20)/ma20*100
        
        # Volume check
        vols=df2['vol'].values[-20:]
        today_vol=vols[-1]
        avg_vol=sum(vols[:-1])/max(len(vols)-1,1)
        vol_ratio=today_vol/avg_vol if avg_vol>0 else 0
        
        # Scoring: 低位+大单买+没涨+量稳
        score=0
        if dev<3: score+=20  # near MA20
        if dev<0: score+=10  # below MA20 (better buying opportunity)
        if net>1: score+=15
        if net>5: score+=10
        if bp>55: score+=15
        if bp>60: score+=10
        if abs(pct)<2: score+=10  # not moved yet
        if abs(pct)<1: score+=5
        if 0.5<vol_ratio<2: score+=5  # normal volume
        
        if score>=30:
            results.append((score,net,bp,pct,dev,code,name))
            
    except Exception as e:
        pass

results.sort(key=lambda x:-x[0])

print(f'\n🔍 低位吸筹候选 (CH大买+低位+没涨):\n')
for score,net,bp,pct,dev,code,name in results[:15]:
    stars='🔥' if score>=60 else '✅' if score>=40 else '→'
    pool_tag='池内' if code in dict(pool) else ''
    print(f'{stars} {code} {name}: {pct:+.1f}% MA{dev:+.0f}% CH{net:+.1f}亿 买{bp:.0f}% 分{score} {pool_tag}')

db.close()
