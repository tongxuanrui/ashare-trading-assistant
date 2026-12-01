# -*- coding: utf-8 -*-
"""Lightweight rt_k quote probe. Usage: python tools/quote.py 512000.SH 510300.SH"""
import sys, os
sys.path.insert(0, '.')
os.environ['NO_PROXY'] = '*'
from core.tushare_proxy import get_proxy


def suf(code):
    c = code.split('.')[0]
    if '.' in code:
        return code
    if c.startswith(('5', '6', '9', '11', '13')):
        return c + '.SH'
    return c + '.SZ'


def main(codes):
    pro = get_proxy()
    tss = [suf(c) for c in codes]
    df = pro.rt_k(ts_code=','.join(tss))
    if df is None or df.empty:
        print('EMPTY')
        return
    for _, r in df.iterrows():
        pre = float(r['pre_close'])
        close = float(r['close'])
        pct = (close - pre) / pre * 100 if pre else 0
        print(f"{r['ts_code']} {r.get('name','')} close={close} pre={pre} pct={pct:+.2f}% open={r['open']} high={r['high']} low={r['low']} time={r.get('trade_time','')} amount={r.get('amount','')}")


if __name__ == '__main__':
    main(sys.argv[1:])
