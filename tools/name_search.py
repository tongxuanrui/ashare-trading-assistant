# -*- coding: utf-8 -*-
"""Fuzzy name search in A-share universe."""
import os, sys
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy

kw = sys.argv[1]
pro = get_proxy()
df = pro.stock_basic(exchange='', list_status='L', fields='ts_code,symbol,name,industry,market')
m = df[df['name'].str.contains(kw, na=False)]
print('match', len(m))
print(m.to_string(index=False))
if len(m) == 0:
    for ch in kw:
        mm = df[df['name'].str.contains(ch, na=False)]
        print(f'--- contains {ch}: {len(mm)}')
        print(mm.head(30).to_string(index=False))
