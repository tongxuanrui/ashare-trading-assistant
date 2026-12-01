# v5.2情绪预喂: 用 /factor/batch 查全部25只 → 写DB
import sys,io,requests,json,sqlite3
sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')

API_KEY=''
BASE='https://realtime-news.top/api'

db=sqlite3.connect('./data/openclaw.db',timeout=5)
db.execute("CREATE TABLE IF NOT EXISTS emotion_cycle_daily(trade_date TEXT PRIMARY KEY,stage TEXT,updated_at TEXT)")
from core.business_store import active_watchlist_codes
codes=active_watchlist_codes()

r=requests.post(f'{BASE}/factor/batch',params={'api_key':API_KEY},json=codes,timeout=10)
scores=[]
if r.status_code==200:
    factors=r.json().get('factors',{})
    for c in codes:
        f=factors.get(c,{})
        if f:
            d=f.get('news_sent_1d',0)*0.3+f.get('news_sent_30m',0)*0.3+f.get('news_sent_3d',0)*0.4
            cf=f.get('news_confirm_30m',0.5);m=f.get('macro_risk_gate',0)
            scores.append(d*cf*(1-max(0,-m)))

from datetime import date
today=date.today().isoformat()
if scores:
    avg=sum(scores)/len(scores);pos=sum(1 for s in scores if s>0.1)/len(scores)
    stage='启动' if avg>0.3 and pos>0.5 else '回暖' if avg>0.1 else '退潮' if avg<-0.2 else '观望'
else: stage='未知'

db.execute("INSERT OR REPLACE INTO emotion_cycle_daily VALUES(?,?,datetime('now'))",(today,stage))
db.commit()
print(f'{today} → {stage}')
db.close()
