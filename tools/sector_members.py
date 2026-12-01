# -*- coding: utf-8 -*-
"""Member detail for given sectors."""
import os, sys, json
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.l2_pg import fetchall

ind = json.load(open('./tmp_industry_map.json', encoding='utf-8'))
days = [d for (d,) in fetchall("select distinct trade_date from stock_l2_daily_features order by trade_date desc limit 25")]
start = days[-1]
rows = fetchall("""
select code, stock_name, exp(sum(ln(1+pct_chg/100.0))) - 1 as ret,
       sum(big_net_300k) bn, sum(total_turnover) amt
from stock_l2_daily_features where trade_date >= %s and pct_chg is not null
group by code, stock_name having count(*) >= 18
""", (start,))
r5 = {c: (rr, bn) for c, rr, bn in fetchall("""
select code, exp(sum(ln(1+pct_chg/100.0))) - 1, sum(big_net_300k)
from stock_l2_daily_features where trade_date >= %s and pct_chg is not null group by code
""", (days[4],))}

for sector in sys.argv[1:]:
    print('===', sector)
    mem = []
    for code, name, ret, bn, amt in rows:
        meta = ind.get(code)
        if not meta or meta[1] != sector:
            continue
        rr5, bn5 = r5.get(code, (0, 0))
        mem.append((rr5 * 100, code, name, ret * 100, bn5 or 0, amt or 0))
    mem.sort(reverse=True)
    for rr5, code, name, ret, bn5, amt in mem[:6]:
        print('  UP %-6s %-8s 5d=%+6.1f%% 24d=%+6.1f%% bn5=%8.0f万 (%5.2f%% of amt)' % (
            code, name, rr5, ret, bn5 / 1e4, bn5 / amt * 100 if amt else 0))
    print('  ...')
    for rr5, code, name, ret, bn5, amt in mem[-4:]:
        print('  DN %-6s %-8s 5d=%+6.1f%% 24d=%+6.1f%% bn5=%8.0f万' % (code, name, rr5, ret, bn5 / 1e4))
