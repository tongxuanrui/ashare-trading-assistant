# -*- coding: utf-8 -*-
"""Quarterly trend + balance items for memory names."""
import os, sys, time
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy

pro = get_proxy()
for c in sys.argv[1:]:
    ts_code = c + ('.SH' if c.startswith(('6', '688')) else '.SZ')
    print('===', c)
    try:
        inc = pro.income(ts_code=ts_code, start_date='20250101', end_date='20261231',
                         fields='end_date,revenue,n_income_attr_p,operate_profit')
        bs = pro.balancesheet(ts_code=ts_code, start_date='20250101', end_date='20261231',
                              fields='end_date,inventories,accounts_receiv,total_assets')
        fi = pro.fina_indicator(ts_code=ts_code, start_date='20250101', end_date='20261231',
                                fields='end_date,grossprofit_margin,netprofit_margin,roe')
    except Exception as e:
        print('ERR', e); continue
    inc = inc.drop_duplicates(subset=['end_date']).sort_values('end_date')
    bs = bs.drop_duplicates(subset=['end_date']).sort_values('end_date')
    fi = fi.drop_duplicates(subset=['end_date']).sort_values('end_date')
    m = inc.merge(bs, on='end_date', how='left').merge(fi, on='end_date', how='left')
    for _, r in m.iterrows():
        print('  %s rev=%.2f亿 np=%.2f亿 gm=%s nm=%s inv=%.2f亿 ar=%.2f亿' % (
            r['end_date'], (r['revenue'] or 0) / 1e8, (r['n_income_attr_p'] or 0) / 1e8,
            ('%.1f' % r['grossprofit_margin']) if r['grossprofit_margin'] == r['grossprofit_margin'] and r['grossprofit_margin'] is not None else 'NA',
            ('%.1f' % r['netprofit_margin']) if r['netprofit_margin'] == r['netprofit_margin'] and r['netprofit_margin'] is not None else 'NA',
            (r['inventories'] or 0) / 1e8, (r['accounts_receiv'] or 0) / 1e8))
    time.sleep(0.35)
