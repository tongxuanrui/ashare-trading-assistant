# -*- coding: utf-8 -*-
"""Rebound screen step 1: rank stocks by 20d drop from PG L2 daily features."""
import sys
sys.path.insert(0, '.')
from core.l2_pg import fetchall

days = fetchall("select distinct trade_date from stock_l2_daily_features order by trade_date desc limit 25")
ds = [d for (d,) in days]
print('dates', ds[0], '..', ds[-1], len(ds))
start = ds[-1]
rows = fetchall("""
select code, stock_name, count(*) n,
       exp(sum(ln(1+pct_chg/100.0))) - 1 as ret,
       sum(case when trade_date > %s then pct_chg else 0 end) as dummy,
       sum(big_net_300k) as big_net,
       sum(total_turnover) as amt,
       avg(turnover_rate) as turn,
       max(pct_chg) as max_up,
       min(pct_chg) as max_dn
from stock_l2_daily_features
where trade_date >= %s and pct_chg is not null
group by code, stock_name
having count(*) >= 18
""", (ds[5], start))
print('universe', len(rows))
# 5d metrics
rows5 = fetchall("""
select code, sum(big_net_300k) bn5, sum(net_active_amount) na5, sum(total_turnover) amt5, count(*) n5
from stock_l2_daily_features
where trade_date >= %s
group by code
""", (ds[4],))
m5 = {c: (bn, na, amt, n) for c, bn, na, amt, n in rows5}

out = []
for code, name, n, ret, _dummy, big_net, amt, turn, mx, mn in rows:
    if ret is None:
        continue
    b5 = m5.get(code)
    out.append((ret, code, name, n, big_net, amt, turn, mx, mn, b5))
out.sort()
print('worst 40 by 20d return:')
for ret, code, name, n, big_net, amt, turn, mx, mn, b5 in out[:40]:
    print("%-8s %-10s ret20=%7.2f%% n=%d big20=%9.0f amt20=%9.0f turn=%5.2f%% maxup=%5.2f maxdn=%6.2f 5d:%s" % (
        code, name or '', ret * 100, n, big_net or 0, amt or 0, turn or 0, mx or 0, mn or 0,
        'bn=%.0f na=%.0f amt=%.0f n=%d' % (b5[0] or 0, b5[1] or 0, b5[2] or 0, b5[3]) if b5 else 'NA'))
