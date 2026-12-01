# -*- coding: utf-8 -*-
"""Fundamental snapshot for a stock."""
import os, sys
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.tushare_proxy import get_proxy

code = sys.argv[1]
pro = get_proxy()
for api, kw in (('fina_indicator', dict(ts_code=code, limit=6)),
                ('income', dict(ts_code=code, limit=6)),
                ('cashflow', dict(ts_code=code, limit=6))):
    try:
        df = getattr(pro, api)(**kw)
    except Exception as e:
        print(api, 'ERR', e)
        continue
    if df is None or df.empty:
        print(api, 'EMPTY')
        continue
    cols = [c for c in df.columns if c in (
        'end_date', 'report_type', 'netprofit_yoy', 'or_yoy', 'roe', 'debt_to_assets',
        'netprofit_margin', 'grossprofit_margin', 'ocf_to_or', 'ocf_to_opincome',
        'n_income_attr_p', 'total_revenue', 'revenue', 'operate_profit', 'n_cashflow_act',
        'accounts_receiv', 'inventories', 'ocf_yoy')]
    print('===', api)
    print(df[cols].head(6).to_string(index=False))
