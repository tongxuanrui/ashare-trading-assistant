# -*- coding: utf-8 -*-
"""Portfolio value + balance tables probe."""
import sys, os
sys.path.insert(0, '.')
os.environ['NO_PROXY'] = '*'
from core.l2_pg import fetchall
import tushare as ts

tabs = fetchall("""select table_name from information_schema.tables where table_schema='public'
 and (table_name like %s or table_name like %s or table_name like %s)""",
                ('%balance%', '%account%', '%cash%'))
print('tables:', [t[0] for t in tabs])
for (t,) in tabs:
    cols = [c for (c,) in fetchall("select column_name from information_schema.columns where table_name=%s", (t,))]
    print(' ', t, cols[:14])

rows = fetchall("""
select h.code,h.name,h.quantity,h.cost_price,h.ts from holdings h
join (select code,max(ts) mts from holdings where quantity>0 group by code) m
 on m.code=h.code and m.mts=h.ts where h.quantity>0 order by h.code""")
codes = [r[0].split('.')[0] for r in rows]
q = {}
for i in range(0, len(codes), 40):
    d = ts.get_realtime_quotes(codes[i:i+40])
    for _, r in d.iterrows():
        try:
            q[r['code']] = float(r['price'])
        except Exception:
            pass
total = 0
det = []
for code, name, qty, cost, ts_ in rows:
    px = q.get(code.split('.')[0]) or cost
    mv = px * qty
    total += mv
    det.append((mv, code, name, qty, cost, px, (px / cost - 1) * 100))
det.sort(reverse=True)
print('total_mv=%.0f' % total)
for mv, code, name, qty, cost, px, pnl in det:
    print('%-8s %-8s qty=%7d cost=%8.2f px=%8.2f pnl=%+7.2f%% mv=%10.0f w=%5.1f%%' % (
        code, name, qty, cost, px, pnl, mv, mv / total * 100))
