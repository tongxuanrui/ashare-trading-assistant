"""盘前自查 + 飞书推送"""
import subprocess,os,sys,time,requests,json
from core.notification_gateway import enqueue_webhook
sys.path.insert(0,'.')
WEBHOOK=None

errors=[]

# 1. MQTT
r=subprocess.run(['netstat','-ano'],capture_output=True,text=True)
if not any('1883' in l for l in r.stdout.split('\n')):
    errors.append('MQTT未连接')

# 2. CH
from youzi.micro.ch import query as chq
try: chq("SELECT 1")
except Exception as e: errors.append(f'ClickHouse不通: {e}')

# 3. rt_k
import tushare
try:
    pro=tushare.pro_api(os.environ.get('TUSHARE_TOKEN',''))
    pro.rt_k(ts_code='000001.SZ')
except: errors.append('rt_k不通')

# 4. 池子
from core.business_store import watchlist_counts
counts=watchlist_counts()
total,analyze=counts["active"],counts["analyze"]

status='ALL CLEAR' if not errors else '; '.join(errors)
print(f'[{time.strftime("%H:%M")}] {status} | Pool:{total}(A{analyze})')

if errors:
    msg='Pre-market FAIL:\n'+'\n'.join(f'X {e}' for e in errors)
    enqueue_webhook(WEBHOOK,json={'msg_type':'text','content':{'text':msg}},source=__name__)
    print('Pushed to webhook')
