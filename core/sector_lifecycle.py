# 板块生命周期监控 — 启动/高潮/退潮
import sys,io;sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,'.')
from youzi.micro.ch import query as chq
import sqlite3

db=sqlite3.connect('./data/openclaw.db',timeout=15)
from core.business_store import (
    active_watchlist_codes, active_sector_names, sector_codes,
)
active_codes=set(active_watchlist_codes())
sectors = [
    (sector_name,) for sector_name in active_sector_names()
    if any(code in active_codes for code in sector_codes(sector_name))
]

print('板块生命周期:\n')
for (s,) in sectors:
    codes=sector_codes(s)
    ch30=0;ch5=0;today_b=0;today_s=0
    for c in codes:
        tbl='ngts_tick' if c.startswith('6') else 'trans'
        col='Price*Volume' if c.startswith('6') else 'TradePrice*TradeVolume'
        try:
            r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{c}' AND TradeDate>=addDays(today(),-30)")
            if r and r[0] and r[0][0]: ch30+=float(r[0][0])
            r=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{c}' AND TradeDate>=addDays(today(),-5)")
            if r and r[0] and r[0][0]: ch5+=float(r[0][0])
        except: pass
        # yesterday L2
        try:
            from core.l2_pg import fetchone
            b=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=CURRENT_DATE-1 AND buy_no>sell_no",(c,))[0]
            sl=fetchone("SELECT count(*) FROM l2_trans WHERE code=%s AND trade_date=CURRENT_DATE-1 AND buy_no<sell_no",(c,))[0]
            today_b+=b;today_s+=sl
        except: pass
    
    # 生命周期判断
    if ch30>100 and ch5>20: phase='🔥高潮'
    elif ch5>5 and ch30>0: phase='🌊涨潮'
    elif ch30>50 and ch5<0: phase='⚠️退潮'
    elif ch30<0: phase='❄️冰点'
    else: phase='→横盘'
    
    bp=today_b/(today_b+today_s)*100 if today_b+today_s else 0
    print(f'{phase} {s}: CH30={ch30:+.0f}亿 CH5={ch5:+.0f}亿 昨L2={bp:.0f}%')

db.close()
