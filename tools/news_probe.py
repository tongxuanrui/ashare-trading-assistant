# -*- coding: utf-8 -*-
"""Recent news headlines matching keywords (read-only)."""
import sys
sys.path.insert(0, '.')
from core.l2_pg import fetchall

kw = sys.argv[1]
tabs = fetchall("""select table_name from information_schema.tables where table_schema='public'
 and (table_name like %s or table_name like %s)""", ('%news%', '%notice%'))
print('tables', [t[0] for t in tabs])
for (t,) in tabs:
    cols = [c for (c,) in fetchall("select column_name from information_schema.columns where table_name=%s", (t,))]
    tcol = next((c for c in ('publish_time', 'pub_time', 'created_at', 'datetime', 'ts', 'trade_date') if c in cols), None)
    head = next((c for c in ('title', 'headline', 'content', 'summary') if c in cols), None)
    if not tcol or not head:
        continue
    try:
        rows = fetchall("select %s,%s from %s where %s like %%s order by %s desc limit 8" % (tcol, head, t, head, tcol),
                        ('%' + kw + '%',))
    except Exception as e:
        print('ERR', t, e)
        continue
    if rows:
        print('===', t, tcol, head)
        for r in rows:
            print(' ', r[0], str(r[1])[:110])
