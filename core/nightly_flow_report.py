# -*- coding: utf-8 -*-
"""全市场CH主力资金报告 — 每晚21:00自动推飞书群"""
import sys,io,os,json,time
sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,'.')
os.chdir('.')

from clickhouse_driver import Client
from datetime import datetime,date,timedelta
import sqlite3,requests

td=sys.argv[1] if len(sys.argv)>1 else date.today().isoformat()
print(f"全市场CH主力报告 {td}")

# Connect
ch=Client('localhost',port=9000,user='hisdata127',password='',database='share',connect_timeout=30)
db=sqlite3.connect('./data/openclaw.db',timeout=30)
from core.business_store import active_watchlist_pairs

# Get ALL沪深主板 universe (3033 stocks)
from datetime import date as dt_date
from core.ch_mainboard_universe import fetch_mainboard_universe
stocks=fetch_mainboard_universe(as_of=dt_date.today())
all_codes={s.code: s.name for s in stocks}

# Also add pool stocks for labeling
pool_codes=dict(active_watchlist_pairs())
for code,name in pool_codes.items(): all_codes[code]=name

print(f"全市场 {len(all_codes)} 只 (沪深主板全量)")

# Batch query CH flow
results=[]
batch_size=50
codes_list=list(all_codes.keys())
total_batches=(len(codes_list)+batch_size-1)//batch_size

for bi in range(total_batches):
    batch=codes_list[bi*batch_size:(bi+1)*batch_size]
    for code in batch:
        try:
            tbl='ngts_tick' if code[0]=='6' else 'trans'
            col='Price*Volume' if code[0]=='6' else 'TradePrice*TradeVolume'
            rows=ch.execute(f"""
                SELECT sumIf({col},BuyNo>SellNo)/1e8 - sumIf({col},BuyNo<SellNo)/1e8 as net,
                       countIf(BuyNo>SellNo)*100.0/greatest(count(),1) as bp
                FROM {tbl} WHERE SecurityID='{code}' AND TradeDate='{td}'
            """)
            if rows and rows[0] and rows[0][0] is not None:
                net=float(rows[0][0])
                bp=float(rows[0][1] or 0)
                name=all_codes.get(code,code)
                results.append((code,name,net,bp))
        except: pass
    if bi%10==0: print(f"  {bi+1}/{total_batches} batches...")

results.sort(key=lambda x:-x[2])

# Generate report
lines=[]
lines.append(f"📊 童心全市场CH主力报告 {td}")
lines.append(f"扫描: {len(all_codes)}只 | 有数据: {len(results)}只")
lines.append("")

# TOP net buyers
lines.append("🔥 主力净买TOP20:")
for i,(code,name,net,bp) in enumerate(results[:20],1):
    tag='🔴' if bp>55 else '🟢' if bp>50 else '🟡'
    lines.append(f"  {i}. {code} {name}: CH{net:+.1f}亿 买{bp:.0f}% {tag}")

# TOP net sellers
lines.append("")
lines.append("❄️ 主力净卖TOP10:")
sellers=sorted(results,key=lambda x:x[2])[:10]
for i,(code,name,net,bp) in enumerate(sellers,1):
    lines.append(f"  {i}. {code} {name}: CH{net:+.1f}亿 买{bp:.0f}%")

# Sector summary
lines.append("")
lines.append("📈 板块概览(池内):")
# Quick sector map
sectors={}
try:
    for code,name,net,bp in results[:50] if net>0 else []: pass
    # Just use known sectors
    from collections import defaultdict
    sector_sum=defaultdict(float)
    for code,name,net,bp in results:
        # Simple sector detection
        if code.startswith('6'):
            if '000'<=code[:3]<='003': sec='银行'
            elif '600'<=code[:3]<='603': sec='周期'
            elif code[:3]=='688': sec='科创板'
            else: sec='沪市主板'
        else: sec='深市'
        sector_sum[sec]+=net
    for sec,net in sorted(sector_sum.items(),key=lambda x:-x[1])[:8]:
        lines.append(f"  {sec}: CH{net:+.1f}亿")
except: pass

# Pool overlap
lines.append("")
lines.append("🔗 池内TOP:")
pool_results=[r for r in results if r[0] in pool_codes]
for i,(code,name,net,bp) in enumerate(pool_results[:10],1):
    lines.append(f"  {i}. {code} {name}: CH{net:+.1f}亿 买{bp:.0f}%")

msg_text='\n'.join(lines)
print(msg_text)

# Push through the audited notification queue.  The Supervisor is the sole
# network egress, so enforce-mode Codex review cannot be bypassed here.
try:
    from core.notification_gateway import enqueue_text

    queued = enqueue_text(
        msg_text,
        source="nightly_flow_report",
        event_type="market_summary",
        severity="info",
        max_age_seconds=30 * 60,
    )
    print(f"\n📤 审核队列: {'queued' if queued else 'failed'}")
except Exception as e:
    print(f"\n📤 入队失败: {e}")

db.close()
print("Done")
