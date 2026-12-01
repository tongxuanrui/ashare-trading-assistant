# -*- coding: utf-8 -*-
"""Index regime check: MA250 + K-day changes (read-only)."""
import sys, os
sys.path.insert(0, '.')
os.environ['NO_PROXY'] = '*'
from core.tushare_proxy import get_proxy

pro = get_proxy()
for code in sys.argv[1:]:
    df = pro.index_daily(ts_code=code, limit=320)
    if df is None or df.empty:
        print(code, 'EMPTY')
        continue
    df = df.sort_values('trade_date').reset_index(drop=True)
    c = df['close']
    last = c.iloc[-1]
    ma = {m: c.tail(m).mean() for m in (20, 60, 120, 250) if len(c) >= m}
    chg = {k: (last / c.iloc[-1 - k] - 1) * 100 for k in (5, 20, 60, 120) if len(c) > k}
    hi250 = c.tail(250).max()
    print(f"{code} last={last} date={df['trade_date'].iloc[-1]}")
    print('  ' + ' '.join(f"MA{k}={v:.2f}" for k, v in ma.items()))
    print('  ' + ' '.join(f"{k}d={v:+.2f}%" for k, v in chg.items()) + f" 250d_high={hi250} dd={(last/hi250-1)*100:+.1f}%")
    print(f"  belowMA250={last < ma.get(250, 0)} belowMA20={last < ma.get(20, 0)}")
