# 科技板块趋势监控 — 每天收盘后验证主力是否还在科技
import sys,io,os;sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sqlite3
from youzi.micro.ch import query as chq
from core.business_store import active_watchlist_codes, sector_codes
from core.business_config import set as set_business_config

db=sqlite3.connect('./data/openclaw.db',timeout=10)

# 科技板块: 芯片半导体+AI算力+消费电子
tech_sectors=['芯片半导体','AI算力','消费电子']
codes=[]
active_codes=set(active_watchlist_codes())
for s in tech_sectors:
    codes += [
        code for code in sector_codes(s) if code in active_codes
    ]

# 算CH30流向
tech_net=0;tech_in=0;tech_out=0
for c in set(codes):
    tbl='ngts_tick' if c.startswith('6') else 'trans'
    col='Price*Volume' if c.startswith('6') else 'TradePrice*TradeVolume'
    try:
        rows=chq(f"SELECT sumIf({col},BuyNo>SellNo)/1e8-sumIf({col},BuyNo<SellNo)/1e8 FROM {tbl} WHERE SecurityID='{c}' AND TradeDate>=addDays(today(),-30)")
        net=float(rows[0][0] or 0) if rows and rows[0] else 0
        tech_net+=net
        if net>0: tech_in+=1
        else: tech_out+=1
    except: pass

print(f'科技板块CH30: {tech_net:+.1f}亿')
print(f'  流入: {tech_in}只  流出: {tech_out}只')
if tech_net>0 and tech_in>tech_out:
    print('  ✅ 趋势在 — 钱在科技')
elif tech_net<0 or tech_out>tech_in*2:
    print('  ⚠️ 趋势弱 — 钱在流出科技')
else:
    print('  🟡 分化 — 科技内部轮动')

# 写入DB
set_business_config(
    "tech_sector_trend",
    f"net={tech_net:.0f}亿 in={tech_in} out={tech_out}",
)
db.close()
