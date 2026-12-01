# -*- coding: utf-8 -*-
"""ETF/index daily + realtime snapshot helper (read-only)."""
import sys, os
sys.path.insert(0, '.')
os.environ['NO_PROXY'] = '*'
import tushare as ts
from core.tushare_proxy import get_proxy
from core.config import get_tushare_token

pro = get_proxy()
code = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 140

try:
    df = pro.fund_daily(ts_code=code, limit=n)
except Exception as e:
    print('fund_daily fail:', e)
    df = None
if df is None or df.empty:
    try:
        df = pro.daily(ts_code=code, limit=n)
    except Exception as e:
        print('daily fail:', e)
        df = None
if df is None or df.empty:
    print('EMPTY')
    sys.exit(0)

df = df.sort_values('trade_date').reset_index(drop=True)
c = df['close']
for m in (5, 10, 20, 60, 120, 250):
    if len(c) >= m:
        print(f'MA{m}={c.tail(m).mean():.4f}')
print('last rows:')
for _, r in df.tail(12).iterrows():
    print(r['trade_date'], f"o={r['open']} h={r['high']} l={r['low']} c={r['close']} pct={r.get('pct_chg')} vol={r.get('vol')} amt={r.get('amount')}")
hi = c.max(); lo = c.min()
print(f'window {len(c)}d hi={hi} lo={lo} pos={(c.iloc[-1]-lo)/(hi-lo)*100:.1f}%')
print(f'250d high={c.tail(250).max()} low={c.tail(250).min()} last={c.iloc[-1]} drawdown_from_high={(c.iloc[-1]/c.tail(250).max()-1)*100:.2f}%')
for k in (5, 10, 20, 60):
    if len(c) > k:
        print(f'{k}d change={(c.iloc[-1]/c.iloc[-1-k]-1)*100:+.2f}%')
