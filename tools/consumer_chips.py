# -*- coding: utf-8 -*-
"""Consumer-chip universe snapshot: fundamentals + trend + today."""
import os, sys, json, time
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy
import tushare as ts

pro = get_proxy()
codes = """688018 688608 688591 688332 688049 688099 603893 300458 300613 688595 300327
300661 688798 688381 688601 688209 688484 300782 688153 603501 688728 688213 603160
603986 688766 688110 001309 301308 688525 688286""".split()
out = []
q = {}
for i in range(0, len(codes), 40):
    try:
        d = ts.get_realtime_quotes(codes[i:i+40])
        for _, r in d.iterrows():
            try:
                pre = float(r['pre_close']); px = float(r['price'])
                q[r['code']] = (px / pre - 1) * 100 if pre else None
            except Exception:
                pass
    except Exception:
        pass

for c in codes:
    ts_code = c + ('.SH' if c.startswith(('6', '688')) else '.SZ')
    try:
        sb = pro.stock_basic(ts_code=ts_code, fields='name,industry')
        name = sb['name'].iloc[0] if sb is not None and not sb.empty else ''
        fi = pro.fina_indicator(ts_code=ts_code, period='20260630')
        inc = pro.income(ts_code=ts_code, period='20260630')
        cf = pro.cashflow(ts_code=ts_code, period='20260630')
        db = pro.daily_basic(ts_code=ts_code, limit=1)
        dl = pro.daily(ts_code=ts_code, limit=25)
    except Exception as e:
        print('ERR', c, e); continue
    def f(df, col):
        try:
            v = df[col].iloc[0]
            return float(v) if v == v and v is not None else None
        except Exception:
            return None
    rev = f(fi, 'or_yoy'); npf = f(fi, 'netprofit_yoy'); roe = f(fi, 'roe')
    ocf = f(cf, 'n_cashflow_act'); ocf = ocf / 1e8 if ocf is not None else None
    pe = f(db, 'pe_ttm'); mv = f(db, 'circ_mv'); mv = mv / 1e4 if mv is not None else None
    if dl is None or dl.empty or len(dl) < 21:
        r20 = r5 = None
    else:
        dl = dl.sort_values('trade_date').reset_index(drop=True)
        r20 = (dl['close'].iloc[-1] / dl['close'].iloc[-21] - 1) * 100
        r5 = (dl['close'].iloc[-1] / dl['close'].iloc[-6] - 1) * 100
    out.append(dict(code=c, name=name, rev=rev, np=npf, ocf=ocf, roe=roe, pe=pe, mv=mv, r20=r20, r5=r5, today=q.get(c)))
    time.sleep(0.32)

out.sort(key=lambda x: -(x['np'] or -999))
print('%-6s %-8s %8s %8s %8s %6s %7s %7s %7s %8s %7s' % ('code','name','rev_yoy','np_yoy','ocf亿','roe','pe','mv亿','20d','5d','today'))
for x in out:
    fmt = lambda v, p=1: ('%+.*f' % (p, v)) if v is not None else 'NA'
    print('%-6s %-8s %8s %8s %8s %6s %7s %7s %7s %8s %7s' % (
        x['code'], x['name'], fmt(x['rev']), fmt(x['np']), ('%.2f' % x['ocf']) if x['ocf'] is not None else 'NA',
        ('%.1f' % x['roe']) if x['roe'] is not None else 'NA', ('%.1f' % x['pe']) if x['pe'] else 'NA',
        ('%.0f' % x['mv']) if x['mv'] else 'NA', fmt(x['r20']), fmt(x['r5']), fmt(x['today'])))
json.dump(out, open('./tmp_consumer_chips.json', 'w', encoding='utf-8'), ensure_ascii=False)
