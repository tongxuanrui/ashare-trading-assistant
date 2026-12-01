# -*- coding: utf-8 -*-
"""
每日21:00复盘 v2.0
用CH全量L2 回看全天真相
自动推送飞书群
用法: python core/daily_review.py [日期]
"""
import sys,io,os,json
sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import datetime,date,timedelta

# 日期: 参数或今天(交易日)
if len(sys.argv)>1:
    td=sys.argv[1]
else:
    td=date.today().isoformat()

print(f"\n{'='*40}")
print(f"  童心每日复盘 {td} 21:00")
print(f"{'='*40}")

from youzi.micro.ch import query as chq
from core.business_store import (
    active_watchlist_codes, watchlist_name,
    active_sector_names, sector_codes,
)
from core.l2_pg import fetchall

# ── 1. 板块CH ──
print(f"\n📊 板块CH大单流向")
sectors=[(name,) for name in active_sector_names()]
sector_ch={}
for (s,) in sectors:
    codes=sector_codes(s)
    net=0
    for bare in codes:
        tbl='ngts_tick' if bare.startswith('6') else 'trans'
        col='Price*Volume' if bare.startswith('6') else 'TradePrice*TradeVolume'
        evt="TickType='T'" if bare.startswith('6') else "ExecType='1'"
        try:
            rows=chq(f"SELECT sumIf({col},BuyNo>SellNo AND {col}>=1000000)/1e8 - sumIf({col},BuyNo<SellNo AND {col}>=1000000)/1e8 FROM {tbl} PREWHERE TradeDate='{td}' WHERE SecurityID='{bare}' AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo")
            if rows and rows[0] and rows[0][0]: net+=float(rows[0][0])
        except: pass
    sector_ch[s]=net

rank=sorted(sector_ch.items(),key=lambda x:-x[1])
print(f"  🔥 买: {' | '.join([f'{k}{v:+.1f}亿' for k,v in rank[:3] if v!=0])}")
print(f"  🧊 卖: {' | '.join([f'{k}{v:+.1f}亿' for k,v in rank[-3:] if v!=0])}")

# ── 2. 持仓 ──
print(f"\n📈 持仓CH")
holds=[
    (code,quantity,cost,stop,watchlist_name(code, name or code))
    for code,name,quantity,cost,stop in fetchall("""
        SELECT code,name,quantity,cost_price,stop_loss
        FROM current_positions WHERE quantity>0
    """)
]
for code,qty,cost,stop,name in holds:
    tbl='ngts_tick' if code.startswith('6') else 'trans'
    col='Price*Volume' if code.startswith('6') else 'TradePrice*TradeVolume'
    evt="TickType='T'" if code.startswith('6') else "ExecType='1'"
    try:
        rows=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8 - sumIf({col},BuyNo<SellNo)/1e8, greatest(countIf(BuyNo>SellNo)*100.0/count(),0) FROM {tbl} PREWHERE TradeDate='{td}' WHERE SecurityID='{code}' AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo")
        if rows and rows[0]:
            net,bp=float(rows[0][0] or 0),float(rows[0][1] or 0)
            tag='⚠️' if net<-0.3 else '🔴' if net<-1 else '✅'
            print(f"  {code} {name}: CH{net:+.1f}亿 买{bp:.0f}% {tag}")
    except: print(f"  {code} {name}: CH无数据")

# ── 3. 极端 ──
print(f"\n🔍 池内CH极端")
codes=active_watchlist_codes()
extreme=[]
for code in codes:
    tbl='ngts_tick' if code.startswith('6') else 'trans'
    col='Price*Volume' if code.startswith('6') else 'TradePrice*TradeVolume'
    evt="TickType='T'" if code.startswith('6') else "ExecType='1'"
    try:
        rows=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8 - sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} PREWHERE TradeDate='{td}' WHERE SecurityID='{code}' AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo")
        if rows and rows[0] and rows[0][0]:
            net=float(rows[0][0])
            if abs(net)>=1: extreme.append((code,net))
    except: pass
extreme.sort(key=lambda x:-x[1])
for code,net in extreme[:10]: print(f"  {code}: CH{net:+.1f}亿")

# ── 4. PG拆单 ──
print(f"\n🕵️ PG拆单")
try:
    import psycopg2
    from core.local_secrets import get_l2_pg_dsn
    pg=psycopg2.connect(get_l2_pg_dsn())
    cur=pg.cursor()
    cur.execute(f"SELECT code,count(*) FROM (SELECT code,channel FROM l2_order WHERE trade_date='{td}' AND channel>0 GROUP BY code,channel HAVING count(*)>=5) GROUP BY code")
    sp=cur.fetchall()
    if sp:
        for c,n in sp: print(f"  ⚠️ {c}: {n}组拆单")
    else: print(f"  全池无拆单")
    pg.close()
except Exception as e: print(f"  PG未连接")

# ── 5. 自问 ──
print(f"\n📝 复盘四问")
print(f"  1. 数据驱动 vs 情绪驱动?")
print(f"  2. 最准/最不准判断? 原因?")
print(f"  3. 板块新发现?")
print(f"  4. 重来会改哪个决定?")
print(f"\n{'='*40}\n")
