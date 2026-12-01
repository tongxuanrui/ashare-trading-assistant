# -*- coding: utf-8 -*-
"""Fundamentals for rebound shortlist."""
import os, sys, json, time
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy

pro = get_proxy()
codes = sys.argv[1:]
print('code name industry | H1 rev_yoy np_yoy ocf(亿) ocf_yoy roe debt | 2025 np_yoy')
for c in codes:
    ts_code = c + ('.SH' if c.startswith(('5', '6', '9', '11', '13', '688')) else '.SZ')
    try:
        basic = pro.stock_basic(ts_code=ts_code, fields='ts_code,name,industry')
        name = basic['name'].iloc[0] if basic is not None and not basic.empty else ''
        ind = basic['industry'].iloc[0] if basic is not None and not basic.empty else ''
        fi = pro.fina_indicator(ts_code=ts_code, limit=8)
        inc = pro.income(ts_code=ts_code, limit=8)
        cf = pro.cashflow(ts_code=ts_code, limit=8)
    except Exception as e:
        print(c, 'ERR', e)
        continue
    d = {}
    if fi is not None and not fi.empty:
        fi = fi.drop_duplicates(subset=['end_date'])
        for _, r in fi.iterrows():
            d[r['end_date']] = r
    def g(ed, key):
        r = d.get(ed)
        if r is None:
            return None
        v = r.get(key)
        try:
            return float(v)
        except Exception:
            return None
    rev = np_ = ocf = None
    if inc is not None and not inc.empty:
        inc = inc.drop_duplicates(subset=['end_date'])
        row = inc[inc['end_date'] == '20260630']
        if not row.empty:
            rev = float(row['revenue'].iloc[0]) / 1e8
            np_ = float(row['n_income_attr_p'].iloc[0]) / 1e8
    if cf is not None and not cf.empty:
        cf = cf.drop_duplicates(subset=['end_date'])
        row = cf[cf['end_date'] == '20260630']
        if not row.empty:
            ocf = float(row['n_cashflow_act'].iloc[0]) / 1e8
    print("%-6s %-8s %-8s | %s %s %s %s %s %s | %s" % (
        c, name, ind,
        ('%+.1f' % g('20260630', 'or_yoy')) if g('20260630', 'or_yoy') is not None else 'NA',
        ('%+.1f' % g('20260630', 'netprofit_yoy')) if g('20260630', 'netprofit_yoy') is not None else 'NA',
        ('%.2f' % ocf) if ocf is not None else 'NA',
        ('%+.1f' % g('20260630', 'ocf_yoy')) if g('20260630', 'ocf_yoy') is not None else 'NA',
        ('%.1f' % g('20260630', 'roe')) if g('20260630', 'roe') is not None else 'NA',
        ('%.0f' % g('20260630', 'debt_to_assets')) if g('20260630', 'debt_to_assets') is not None else 'NA',
        ('%+.1f' % g('20251231', 'netprofit_yoy')) if g('20251231', 'netprofit_yoy') is not None else 'NA'))
    time.sleep(0.35)
