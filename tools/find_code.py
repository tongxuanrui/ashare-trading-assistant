# -*- coding: utf-8 -*-
"""Find code across PG tables (read-only)."""
import sys, os
sys.path.insert(0, '.')
from core.l2_pg import fetchall

code = sys.argv[1]
tables = fetchall("""select table_name from information_schema.columns
 where column_name in ('code','ts_code','symbol') and table_schema='public' order by 1""")
seen = []
for (t,) in tables:
    if t in seen:
        continue
    seen.append(t)
for t in seen:
    try:
        rows = fetchall(f"select * from {t} limit 0")
    except Exception:
        continue
    # get column list
    cols = fetchall(f"""select column_name from information_schema.columns where table_name='{t}'""")
    names = [c for (c,) in cols]
    key = 'code' if 'code' in names else ('ts_code' if 'ts_code' in names else ('symbol' if 'symbol' in names else None))
    if not key:
        continue
    try:
        r = fetchall(f"select count(*) from {t} where {key} like %s", (f'%{code}%',))
        if r and r[0][0]:
            print(t, key, r[0][0])
    except Exception:
        pass
