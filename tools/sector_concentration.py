# -*- coding: utf-8 -*-
"""Check whether sector flow is driven by one stock."""
import os, sys, json
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.l2_pg import fetchall

ind = json.load(open('./tmp_industry_map.json', encoding='utf-8'))
days = [d for (d,) in fetchall("select distinct trade_date from stock_l2_daily_features order by trade_date desc limit 25")]
rows = fetchall("""
select code, stock_name, sum(big_net_300k) bn5, sum(total_turnover) amt5
from stock_l2_daily_features where trade_date >= %s group by code, stock_name
""", (days[4],))
for sector in sys.argv[1:]:
    mem = [(bn or 0, amt or 0, c, n) for c, n, bn, amt in rows if ind.get(c, ('', ''))[1] == sector]
    tot_bn = sum(m[0] for m in mem); tot_amt = sum(m[1] for m in mem)
    mem.sort(reverse=True)
    top = mem[:3]
    ex = [(tot_bn - sum(m[0] for m in top)), (tot_amt - sum(m[1] for m in top))]
    print('%-8s n=%3d total=%7.2f%% (bn=%.1f亿 amt=%.0f亿) | excl top3: %.2f%%' % (
        sector, len(mem), tot_bn / tot_amt * 100 if tot_amt else 0, tot_bn / 1e8, tot_amt / 1e8,
        ex[0] / ex[1] * 100 if ex[1] else 0))
    for bn, amt, c, n in top:
        print('    %-6s %-8s bn5=%8.0f万 amt=%7.0f亿 (%5.2f%%)' % (c, n, bn / 1e4, amt / 1e8, bn / amt * 100 if amt else 0))
