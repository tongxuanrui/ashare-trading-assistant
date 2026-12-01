# -*- coding: utf-8 -*-
"""Print saved candidates compactly."""
import json
cs = json.load(open('./tmp_rebound_cands.json', encoding='utf-8'))
cs.sort(key=lambda x: -x['ratio5'])
print(len(cs))
print('code name ret20 turn amt20亿 bn5万 r5% na5万 close pe mv亿 pos250 vsMA20 vsMA60')
for c in cs:
    print("%-6s %-8s %6.1f %5.2f %7.0f %8.0f %5.2f %9.0f %8.2f %6s %6.0f %5.1f %6.1f %6.1f" % (
        c['code'], c['name'], c['ret'], c['turn'], c['amt'] / 1e8, c['b5'] / 1e4, c['ratio5'],
        c['na5'] / 1e4, c['close'], ('%.0f' % c['pe']) if c['pe'] else 'NA', c['mv'] or 0, c['pos'],
        (c['close'] / c['ma20'] - 1) * 100, (c['close'] / c['ma60'] - 1) * 100))
