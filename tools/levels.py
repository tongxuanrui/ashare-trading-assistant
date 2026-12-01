# -*- coding: utf-8 -*-
"""Key levels for rebound watchlist."""
import os, sys
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy
import tushare as ts

pro = get_proxy()
for c in sys.argv[1:]:
    ts_code = c + ('.SH' if c.startswith(('6', '688', '5')) else '.SZ')
    d = pro.daily(ts_code=ts_code, limit=40).sort_values('trade_date').reset_index(drop=True)
    rt = ts.get_realtime_quotes([c]).iloc[0]
    px = float(rt['price']); pre = float(rt['pre_close']); low_t = float(rt['low']); high_t = float(rt['high'])
    ma5 = d['close'].tail(5).mean(); ma10 = d['close'].tail(10).mean(); ma20 = d['close'].tail(20).mean()
    lo10 = min(d['low'].tail(10).min(), low_t)
    hi20 = d['high'].tail(20).max()
    recent_high = d['high'].tail(25).max()
    # 38.2% retrace of decline from recent high to current low
    tgt1 = lo10 + (recent_high - lo10) * 0.382
    tgt2 = lo10 + (recent_high - lo10) * 0.5
    print("%s px=%.2f today=%+.2f%% low_t=%.2f MA5=%.2f MA10=%.2f MA20=%.2f lo10=%.2f hi25=%.2f tgt38=%.2f tgt50=%.2f" % (
        c, px, (px / pre - 1) * 100, low_t, ma5, ma10, ma20, lo10, recent_high, tgt1, tgt2))
