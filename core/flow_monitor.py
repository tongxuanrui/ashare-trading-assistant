# 资金流向监控 — 跟踪钱从哪来到哪去
import sys,io;sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,'.')
from youzi.micro.ch import query as chq
from core.business_store import (
    active_watchlist_pairs, watchlist_name, sector_codes,
)
pool=active_watchlist_pairs()

# CH5: 近5日流向 (找三安的钱去哪了)
flows=[]
for code,name in pool:
    tbl='ngts_tick' if code.startswith('6') else 'trans'
    col='Price*Volume' if code.startswith('6') else 'TradePrice*TradeVolume'
    evt="TickType='T'" if code.startswith('6') else "ExecType='1'"
    try:
        r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} PREWHERE TradeDate>=addDays(today(),-5) WHERE SecurityID='{code}' AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo")
        ch5=float(r[0][0] or 0) if r and r[0] else 0
        if ch5>5: flows.append((ch5,code,name))
    except: pass

flows.sort(key=lambda x:-x[0])

print('近5日资金流入TOP10 (三安同期流出43亿):\n')
for ch5,code,name in flows[:10]:
    print(f'  {code} {name}: CH5={ch5:+.0f}亿')

# 三安的钱可能流向: 同板块更强的票
print('\n芯片半导体板块内 (三安同期跑输):')
active_codes={code for code,_ in pool}
chip_codes=[
    code for code in sector_codes('芯片半导体')
    if code in active_codes
]
for c in chip_codes:
    if c=='600703': continue
    tbl='ngts_tick' if c.startswith('6') else 'trans'
    col='Price*Volume' if c.startswith('6') else 'TradePrice*TradeVolume'
    evt="TickType='T'" if c.startswith('6') else "ExecType='1'"
    r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} PREWHERE TradeDate>=addDays(today(),-5) WHERE SecurityID='{c}' AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo")
    ch5=float(r[0][0] or 0) if r and r[0] else 0
    n=(watchlist_name(c,c),)
    if ch5>0:
        print(f'  {c} {n[0]}: CH5={ch5:+.0f}亿 ← 三安的钱在这?')
