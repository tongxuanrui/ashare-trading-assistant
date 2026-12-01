# -*- coding: utf-8 -*-
"""Sector L2 feature dump (read-only)."""
import sys
sys.path.insert(0, '.')
from core.l2_pg import fetchall

kw = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 12
cols = fetchall("""select column_name from information_schema.columns
 where table_name='sector_l2_daily_features' order by ordinal_position""")
names = [c for (c,) in cols]
if 'sector_name' in names:
    key = 'sector_name'
elif 'sector' in names:
    key = 'sector'
else:
    key = 'name'
print('KEY', key, 'COLS', ','.join(names))
secs = fetchall(f"select distinct {key} from sector_l2_daily_features where {key} like %s", ('%' + kw + '%',))
print('sectors:', [s[0] for s in secs][:20])
for (s,) in secs[:3]:
    rows = fetchall(f"select * from sector_l2_daily_features where {key}=%s order by trade_date desc limit {n}", (s,))
    print('===', s)
    for r in rows:
        d = dict(zip(names, r))
        keep = {k: d[k] for k in names if k in ('trade_date','pct_chg','net_active_amount','big_net_300k','big_net_ratio','turnover','total_turnover','stock_count','up_count')}
        print(keep)
