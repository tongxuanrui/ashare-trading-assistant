# -*- coding: utf-8 -*-
"""Sector rotation board: 20d/5d median returns + big-order flows by tushare industry, plus today's intraday."""
import os, sys, json, time
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.l2_pg import fetchall
from core.tushare_proxy import get_proxy
import tushare as ts

pro = get_proxy()
cache = './tmp_industry_map.json'
if os.path.exists(cache):
    ind = json.load(open(cache, encoding='utf-8'))
else:
    df = pro.stock_basic(exchange='', list_status='L', fields='ts_code,symbol,name,industry', limit=6000)
    ind = {r['symbol']: (r['name'], r['industry']) for _, r in df.iterrows()}
    json.dump(ind, open(cache, 'w', encoding='utf-8'), ensure_ascii=False)

days = [d for (d,) in fetchall("select distinct trade_date from stock_l2_daily_features order by trade_date desc limit 25")]
start = days[-1]
rows = fetchall("""
select code, stock_name, count(*) n,
       exp(sum(ln(1+pct_chg/100.0))) - 1 as ret,
       sum(big_net_300k) bn, sum(total_turnover) amt
from stock_l2_daily_features
where trade_date >= %s and pct_chg is not null
group by code, stock_name having count(*) >= 18
""", (start,))
rows5 = fetchall("""
select code, exp(sum(ln(1+pct_chg/100.0))) - 1 as ret5,
       sum(big_net_300k) bn5, sum(total_turnover) amt5
from stock_l2_daily_features
where trade_date >= %s and pct_chg is not null
group by code
""", (days[4],))
m5 = {c: (r5, bn5, amt5) for c, r5, bn5, amt5 in rows5}

agg = {}
for code, name, n, ret, bn, amt in rows:
    if not name or 'ST' in name.upper() or '退' in name:
        continue
    meta = ind.get(code)
    if not meta:
        continue
    sector = meta[1] or '其他'
    r5, bn5, amt5 = m5.get(code, (0, 0, 0))
    a = agg.setdefault(sector, dict(n=0, rets=[], rets5=[], bn=0, amt=0, bn5=0, amt5=0))
    a['n'] += 1
    a['rets'].append(ret * 100 if ret is not None else 0)
    a['rets5'].append(r5 * 100 if r5 is not None else 0)
    a['bn'] += bn or 0
    a['amt'] += amt or 0
    a['bn5'] += bn5 or 0
    a['amt5'] += amt5 or 0

def med(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0

board = []
for s, a in agg.items():
    if a['n'] < 8:
        continue
    board.append(dict(sector=s, n=a['n'], r20=med(a['rets']), r5=med(a['rets5']),
                      bn5=a['bn5'], amt5=a['amt5'], bn=a['bn'], amt=a['amt'],
                      p5=a['bn5'] / a['amt5'] * 100 if a['amt5'] else 0,
                      p20=a['bn'] / a['amt'] * 100 if a['amt'] else 0,
                      up5=sum(1 for x in a['rets5'] if x > 0) / a['n'] * 100))

# today intraday
codes = [c for c in ind if c in {r[0] for r in rows}]
today = {}
for i in range(0, len(codes), 80):
    chunk = codes[i:i+80]
    try:
        d = ts.get_realtime_quotes(chunk)
    except Exception:
        continue
    for _, r in d.iterrows():
        try:
            pre = float(r['pre_close']); px = float(r['price'])
            if pre <= 0 or px <= 0:
                continue
            today[r['code']] = (px / pre - 1) * 100
        except Exception:
            pass

agg2 = {}
for c, v in today.items():
    meta = ind.get(c)
    if not meta:
        continue
    agg2.setdefault(meta[1] or '其他', []).append(v)

print('%-10s %4s %8s %8s %7s %7s %7s %7s' % ('sector', 'n', 'med20d', 'med5d', 'up5%', 'bn5/amt', 'bn20/amt', 'today'))
out = []
for b in board:
    tv = agg2.get(b['sector'], [])
    b['today'] = med(tv) if tv else 0
    out.append(b)
out.sort(key=lambda x: -x['today'])
for b in out:
    print('%-10s %4d %7.1f%% %7.1f%% %6.0f%% %6.2f%% %7.2f%% %6.2f%%' % (
        b['sector'], b['n'], b['r20'], b['r5'], b['up5'], b['p5'], b['p20'], b['today']))
json.dump(out, open('./tmp_sector_board.json', 'w', encoding='utf-8'), ensure_ascii=False)
