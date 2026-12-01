# -*- coding: utf-8 -*-
import os, sys
os.environ['NO_PROXY'] = '*'
import tushare as ts

codes = sys.argv[1:]
d = ts.get_realtime_quotes(codes)
for _, r in d.iterrows():
    try:
        pre = float(r['pre_close']); px = float(r['price'])
        vol = float(r['volume']) / 100.0  # hand
        amt = float(r['amount']) / 1e8      # yi
        pct = (px / pre - 1) * 100 if pre else 0
        print("%s %s px=%.3f pre=%.3f pct=%+.2f%% vol=%.0f手 amt=%.2f亿 high=%.2f low=%.2f b1=%.2f/%s a1=%.2f/%s t=%s"
              % (r['code'], r['name'], px, pre, pct, vol, amt, float(r['high']), float(r['low']),
                 float(r['b1_p']), r['b1_v'], float(r['a1_p']), r['a1_v'], r['time']))
    except Exception as e:
        print(r['code'], r['name'], 'ERR', e)
