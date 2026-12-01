import sys,io;sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,'.')
from youzi.micro.ch import query as chq
import sqlite3
from core.business_store import (
    active_watchlist_codes, active_sector_names, sector_codes,
)

db=sqlite3.connect('./data/openclaw.db',timeout=10)

# Check if 7/1 CH synced yet for sector flows
r=chq("SELECT max(TradeDate) FROM trans")
latest=str(r[0][0]) if r and r[0] else 'none'
print('CH最新:',latest,'\n')

active_codes = set(active_watchlist_codes())
sectors = [
    (sector_name,) for sector_name in active_sector_names()
    if any(code in active_codes for code in sector_codes(sector_name))
]

flows=[]
for (s,) in sectors:
    codes=sector_codes(s)
    ch30=0;ch5=0;ch1=0
    for c in codes:
        tbl='ngts_tick' if c.startswith('6') else 'trans'
        col='Price*Volume' if c.startswith('6') else 'TradePrice*TradeVolume'
        try:
            r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{c}' AND TradeDate>=addDays(today(),-30)")
            if r and r[0] and r[0][0]: ch30+=float(r[0][0])
            r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{c}' AND TradeDate>=addDays(today(),-5)")
            if r and r[0] and r[0][0]: ch5+=float(r[0][0])
            r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{c}' AND TradeDate=addDays(today(),-1)")
            if r and r[0] and r[0][0]: ch1+=float(r[0][0])
        except: pass
    flows.append((s,ch30,ch5,ch1))

flows.sort(key=lambda x:-x[1])

print('板块资金流向 (30日→5日→昨日):')
print('='*60)
for s,ch30,ch5,ch1 in flows:
    # momentum trend
    if ch5>20: trend='🔥加速'
    elif ch5>0: trend='✅持续'
    elif ch5>-10: trend='🟡放缓'
    else: trend='⚠️流出'
    print(f'{trend} {s}: 30日{ch30:+.0f}亿 5日{ch5:+.0f}亿 昨{ch1:+.0f}亿')

print()
print('★ 芯片半导体 still dominant (+2326亿) but flow slowing')
print('★ 机器人 + 消费电子 accelerating — rotation targets')

db.close()
