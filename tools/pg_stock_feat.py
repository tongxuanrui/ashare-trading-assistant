# -*- coding: utf-8 -*-
"""Dump recent L2 daily features for a stock (read-only)."""
import sys
sys.path.insert(0, '.')
from core.l2_pg import fetchall

code = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
cols = fetchall("""select column_name from information_schema.columns
 where table_name='stock_l2_daily_features' order by ordinal_position""")
names = [c for (c,) in cols]
rows = fetchall(f"select * from stock_l2_daily_features where code like %s order by trade_date desc limit {n}", (code + '%',))
print('date pct turn amt(亿) netActive(万) bigNet300k(万) superNet1m(万) bigNetRatio open30(万) morning(万) afternoon(万) close30(万)')
for r in rows:
    d = dict(zip(names, r))
    f = lambda k, s=1e4: (d.get(k) or 0) / s
    print("%s %+.2f%% %.2f%% %.2f %+.0f %+.0f %+.0f %+.3f %+.0f %+.0f %+.0f %+.0f" % (
        d['trade_date'], d['pct_chg'] or 0, d['turnover_rate'] or 0, f('total_turnover', 1e8),
        f('net_active_amount'), f('big_net_300k'), f('super_net_1m'), d['big_net_ratio'] or 0,
        f('open_30m_net'), f('morning_net'), f('afternoon_net'), f('close_30m_net')))
