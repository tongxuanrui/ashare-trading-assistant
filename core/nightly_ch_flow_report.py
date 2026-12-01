# -*- coding: utf-8 -*-
"""童心CH全市场资金报告 v3 — 珍宝岛同款CH发现+行业分析"""
import sys,io,os,json,time
sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')
sys.path.insert(0,'.');os.chdir('.')
from datetime import date,datetime
import sqlite3,requests
from collections import defaultdict
from core.ch_query_gateway import QueryPolicy, create_readonly_client
from core.tushare_proxy import get_proxy

td=sys.argv[1] if len(sys.argv)>1 else date.today().isoformat()
print(f"童心CH报告 v3 {td}")

ch=create_readonly_client(QueryPolicy(
    batch_size=500,max_execution_time=60,max_result_rows=1000,
))
p=get_proxy()

# ── 1. 行业分类 ──
df=p.stock_basic(exchange='',list_status='L',fields='ts_code,name,industry')
ind_map=defaultdict(list)
for _,row in df.iterrows():
    code=row['ts_code'].split('.')[0]
    if code[0] in '0236': ind_map[row['industry'] or '其他'].append(code)

industries=sorted(ind_map.keys(),key=lambda x:len(ind_map[x]),reverse=True)[:40]

# ── 2. 批量CH行业查询 ──
sector_result={}
for ind in industries:
    codes=ind_map[ind][:500]
    if len(codes)<5: continue
    sz=[c for c in codes if c[0] in '023'];sh=[c for c in codes if c[0]=='6']
    net=0.0;buy=0.0;sell=0.0;valid=0
    for tbl,codes_batch in [('trans',sz),('ngts_tick',sh)]:
        if not codes_batch: continue
        col='TradePrice*TradeVolume' if tbl=='trans' else 'Price*Volume'
        evt="ExecType='1'" if tbl=='trans' else "TickType='T'"
        in_str=','.join([f"'{c}'" for c in codes_batch])
        try:
            rows=ch.execute(f"SELECT sumIf({col},BuyNo>SellNo AND BuyNo>0 AND SellNo>0)/1e8-sumIf({col},BuyNo<SellNo AND BuyNo>0 AND SellNo>0)/1e8 FROM {tbl} PREWHERE TradeDate='{td}' WHERE SecurityID IN ({in_str}) AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo GROUP BY SecurityID")
            for r in rows:
                if r[0] is not None: net+=float(r[0]);valid+=1
        except: pass
    if valid>=5: sector_result[ind]={'net':net,'valid':valid}

# ── 3. 报告 ──
ranked=sorted(sector_result.items(),key=lambda x:-x[1]['net'])
lines=[f"📊 童心CH资金报告 {td}",f"行业:{len(sector_result)}个",""]

buyers=[(i,d) for i,d in ranked if d['net']>3]
if buyers:
    lines.append("🔥 主力重仓买入:")
    for i,d in buyers[:8]: lines.append(f"  {i}: CH{d['net']:+.1f}亿 ({d['valid']}只)")

mid=[(i,d) for i,d in ranked if 0<d['net']<=3]
if mid:
    lines.append(f"\n✅ 温和流入:")
    for i,d in mid[:5]: lines.append(f"  {i}: CH{d['net']:+.1f}亿")

sellers=[(i,d) for i,d in ranked if d['net']<-1]
if sellers:
    lines.append(f"\n❄️ 主力卖出:")
    for i,d in sellers[-6:]: lines.append(f"  {i}: CH{d['net']:.1f}亿")

# ── 4. 池内TOP ──
from core.business_store import active_watchlist_codes, watchlist_name
pool_codes=active_watchlist_codes()
pool_nets={}
for code in pool_codes:
    try:
        tbl='ngts_tick' if code[0]=='6' else 'trans'
        col='Price*Volume' if code[0]=='6' else 'TradePrice*TradeVolume'
        evt="TickType='T'" if code[0]=='6' else "ExecType='1'"
        rows=ch.execute(f"SELECT sumIf({col},BuyNo>SellNo AND BuyNo>0 AND SellNo>0)/1e8-sumIf({col},BuyNo<SellNo AND BuyNo>0 AND SellNo>0)/1e8 FROM {tbl} PREWHERE TradeDate='{td}' WHERE SecurityID='{code}' AND {evt} AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo")
        if rows and rows[0] and rows[0][0] is not None: pool_nets[code]=float(rows[0][0])
    except: pass

top5=sorted(pool_nets.items(),key=lambda x:-x[1])[:5]
bot5=sorted(pool_nets.items(),key=lambda x:x[1])[:5]
lines.append(f"\n🔗 池内TOP:")
for code,net in top5:
    lines.append(f"  CH买: {code} {watchlist_name(code)}: {net:+.1f}亿")
for code,net in bot5:
    lines.append(f"  CH卖: {code} {watchlist_name(code)}: {net:+.1f}亿")

# ── 5. 明日预判 ──
lines.append(f"\n📈 明日板块预判:")
if buyers:
    lines.append(f"  主线延续: {' | '.join([i[0] for i in buyers[:3]])}")
if sellers:
    lines.append(f"  回避: {' | '.join([i[0] for i in sellers[:3]])}")

# ── 6. 珍宝岛同款CH发现候选 ──
lines.append(f"\n⭐ 精选加池候选(CH全市场发现TOP20):")
try:
    chd_db=sqlite3.connect('./data/ch_discovery.db',timeout=10)
    latest=chd_db.execute("SELECT run_id,target_date FROM discovery_runs WHERE status IN ('shadow_ready','published') ORDER BY rowid DESC LIMIT 1").fetchone()
    if latest:
        run_id,target_date=latest
        candidates=chd_db.execute("""
            SELECT cr.code, cr.name, cr.discovery_score, cr.rank
            FROM candidate_rank cr
            WHERE cr.run_id=? AND cr.rank<=20
            ORDER BY cr.rank
        """,(run_id,)).fetchall()
        if candidates:
            for code,name,score,rank in candidates:
                inpool='池内' if code in pool_codes else ''
                ch_net=pool_nets.get(code,0) if code in pool_codes else 0
                lines.append(f"  #{rank} {code} {name}: CH分{score:.0f} {inpool}")
            lines.append(f"  (CH发现:{run_id[:8]} 全市场3033只筛选→{target_date}使用)")
        else:
            lines.append(f"  候选数据为空 需重新运行CH发现")
    else:
        lines.append(f"  CH发现未运行(明早8:30手动跑)")
    chd_db.close()
except Exception as e:
    lines.append(f"  获取失败:{e}")

msg='\n'.join(lines)
print(msg)

# 该报告仍是单日资金研究稿，尚未经过次日L2、完整v5.2和连续多轮确认。
# 禁止自动或手工直推交易消息群；只保留本地日志供盘后研究。
print("\n🔒 仅本地研究：未通过建仓发布门，不推送消息群")

ch.disconnect()
