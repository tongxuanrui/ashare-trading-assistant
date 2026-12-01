# -*- coding: utf-8 -*-
"""Rebound screen step 2: filter + enrich candidates with tushare daily/fundamentals."""
import os, sys, json, time
os.environ['NO_PROXY'] = '*'
sys.path.insert(0, '.')
from core.l2_pg import fetchall
from core.tushare_proxy import get_proxy

pro = get_proxy()
days = [d for (d,) in fetchall("select distinct trade_date from stock_l2_daily_features order by trade_date desc limit 25")]
start = days[-1]
rows = fetchall("""
select code, stock_name, count(*) n,
       exp(sum(ln(1+pct_chg/100.0))) - 1 as ret,
       sum(big_net_300k) bn, sum(total_turnover) amt, avg(turnover_rate) turn,
       sum(case when pct_chg > 0 then 1 else 0 end) up_days
from stock_l2_daily_features
where trade_date >= %s and pct_chg is not null
group by code, stock_name having count(*) >= 18
""", (start,))
rows5 = fetchall("""
select code, sum(big_net_300k) bn5, sum(net_active_amount) na5, sum(total_turnover) amt5
from stock_l2_daily_features where trade_date >= %s group by code
""", (days[4],))
m5 = {c: (bn or 0, na or 0, amt or 0) for c, bn, na, amt in rows5}

cands = []
for code, name, n, ret, bn, amt, turn, upd in rows:
    if not name or 'ST' in name.upper() or '退' in name:
        continue
    if code.startswith(('4', '8', '9')):
        continue
    if ret is None or ret > -0.22:
        continue
    if (amt or 0) < 20e8:
        continue
    if (turn or 0) > 9:
        continue
    b5, na5, a5 = m5.get(code, (0, 0, 0))
    ratio5 = b5 / a5 * 100 if a5 else 0
    cands.append(dict(code=code, name=name, ret=ret * 100, bn=bn or 0, amt=amt or 0,
                      turn=turn or 0, b5=b5, na5=na5, a5=a5, ratio5=ratio5, upd=upd))
cands.sort(key=lambda x: -x['ratio5'])
print('candidates', len(cands))
print('code name ret20 turn amt20(亿) bn5(万) bn5/amt5% na5(万) latest_close pe circ_mv(亿) pos250 ma20d ma60d')
out = []
for c in cands[:45]:
    code = c['code']
    ts_code = code + ('.SH' if code.startswith(('5', '6', '9', '11', '13', '688')) else '.SZ')
    try:
        d = pro.daily(ts_code=ts_code, limit=260)
        b = pro.daily_basic(ts_code=ts_code, limit=1)
    except Exception as e:
        print('ERR', code, e)
        continue
    if d is None or d.empty:
        continue
    d = d.sort_values('trade_date').reset_index(drop=True)
    close = float(d['close'].iloc[-1])
    c250 = d['close'].tail(250)
    pos = (close - c250.min()) / (c250.max() - c250.min()) * 100 if c250.max() > c250.min() else 0
    ma20 = d['close'].tail(20).mean()
    ma60 = d['close'].tail(60).mean()
    pe = None
    if b is not None and not b.empty:
        try:
            v = b['pe_ttm'].iloc[0]
            if v is not None and v == v:
                pe = float(v)
        except Exception:
            pe = None
    mv = float(b['circ_mv'].iloc[0]) / 1e4 if b is not None and not b.empty else None
    c.update(close=close, pos=pos, ma20=ma20, ma60=ma60, pe=pe, mv=mv, ts_code=ts_code)
    out.append(c)
    print("%-6s %-8s %7.1f%% %5.2f%% %8.0f %8.0f %6.2f%% %9.0f %7.2f %s %6.1f %5.1f%% %5.1f%% %5.1f%%" % (
        code, c['name'], c['ret'], c['turn'], c['amt'] / 1e8, c['b5'] / 1e4, c['ratio5'],
        c['na5'] / 1e4, close, ('%.1f' % pe) if pe else 'NA', mv or 0, pos,
        (close / ma20 - 1) * 100, (close / ma60 - 1) * 100))
json.dump(out, open('./tmp_rebound_cands.json', 'w', encoding='utf-8'), ensure_ascii=False, default=str)
