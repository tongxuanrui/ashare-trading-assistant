# -*- coding: utf-8 -*-
"""Scan watchlist+holdings for a price match (read-only, intraday)."""
import os, sys
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
import tushare as ts
from core.l2_pg import fetchall

target = float(sys.argv[1])
tol = float(sys.argv[2]) if len(sys.argv) > 2 else 0.02

rows = fetchall("select code from watchlist union select code from holdings")
codes = []
for (c,) in rows:
    c = str(c).split('.')[0].zfill(6)
    if c not in codes:
        codes.append(c)
print('universe', len(codes))
hits = []
for i in range(0, len(codes), 40):
    chunk = codes[i:i+40]
    try:
        d = ts.get_realtime_quotes(chunk)
    except Exception as e:
        print('chunk err', e)
        continue
    for _, r in d.iterrows():
        try:
            px = float(r['price'])
        except Exception:
            continue
        if px > 0 and abs(px - target) <= tol:
            hits.append((r['code'], r['name'], px, r['pre_close'], r['time']))
for h in hits:
    print('HIT', h)
print('done', len(hits))
