# -*- coding: utf-8 -*-
"""Detail snapshot for finalists: price, mv, pos, MAs, today pct, listing date."""
import os, sys
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy
import tushare as ts

pro = get_proxy()
codes = sys.argv[1:]
for c in codes:
    ts_code = c + ('.SH' if c.startswith(('5', '6', '9', '11', '13', '688')) else '.SZ')
    d = pro.daily(ts_code=ts_code, limit=260)
    b = pro.daily_basic(ts_code=ts_code, limit=1)
    sb = pro.stock_basic(ts_code=ts_code, fields='name,industry,list_date,total_share,float_share')
    if d is None or d.empty:
        print(c, 'EMPTY'); continue
    d = d.sort_values('trade_date').reset_index(drop=True)
    close = d['close'].iloc[-1]
    c250 = d['close'].tail(250)
    pos = (close - c250.min()) / (c250.max() - c250.min()) * 100
    ma20 = d['close'].tail(20).mean(); ma60 = d['close'].tail(60).mean()
    pe = b['pe_ttm'].iloc[0] if b is not None and not b.empty else None
    mv = b['circ_mv'].iloc[0] / 1e4 if b is not None and not b.empty else None
    try:
        rt = ts.get_realtime_quotes([c])
        pre = float(rt.iloc[0]['pre_close']); px = float(rt.iloc[0]['price'])
        pct = (px / pre - 1) * 100
        chg = "%.2f %+.2f%%" % (px, pct)
    except Exception:
        chg = 'NA'
    print("%-6s %-8s %-6s list=%s close=%.2f today=%s mv=%.0f亿 pe=%s pos250=%.1f%% MA20=%.2f(%.1f%%) MA60=%.2f 20d=%.1f%% 5d=%.1f%%" % (
        c, sb['name'].iloc[0], sb['industry'].iloc[0], sb['list_date'].iloc[0], close, chg, mv or 0,
        ('%.1f' % pe) if pe == pe and pe else 'NA', pos, ma20, (close / ma20 - 1) * 100, ma60,
        (close / d['close'].iloc[-21] - 1) * 100, (close / d['close'].iloc[-6] - 1) * 100))
