"""L2一致性校验+增量同步: 抽样验证→自动补缺"""
import clickhouse_connect, requests
from core.l2_pg import connect_compat
from datetime import datetime

from core.database import DB_PATH
from core.notification_gateway import enqueue_webhook
WEBHOOK = None

ALL_23 = [
    ('000762','深'),('002085','深'),('002261','深'),('002272','深'),('002896','深'),
    ('002906','深'),('300170','深'),('600010','沪'),('600118','沪'),('600206','沪'),
    ('600536','沪'),('600595','沪'),('601899','沪'),('603019','沪'),('000938','深'),
    ('002709','深'),('300339','深'),('600487','沪'),('002015','深'),('300442','深'),
    ('002837','深'),('000815','深'),('002487','深')
]

def to_local_time(h, m, s, ms=0):
    return h * 10000000 + m * 100000 + s * 1000 + ms

def run_consistency_check():
    now = datetime.now()
    date_int = int(now.strftime('%Y%m%d'))
    date_str = now.strftime('%Y-%m-%d')
    
    conn = connect_compat()
    cur = conn.cursor()
    ch = clickhouse_connect.get_client(host='localhost', port=8123,
        username='hisdata127', password='', database='share')
    
    # 抽样验证: 取最近的有效交易小时(9-14点)
    valid_hours = [14,13,11,10,9]
    h = 14
    for vh in valid_hours:
        if now.hour >= vh + 1 or now.hour <= 15:  # 该小时已完整
            h = vh
            break
    t0 = to_local_time(h, 0, 0); t1 = to_local_time(h, 1, 0)
    ch_t0 = '%s %02d:00:00' % (date_str, h)
    ch_t1 = '%s %02d:01:00' % (date_str, h)
    
    sample = [('600206','沪'), ('000762','深')]
    verify_ok = True
    samples_str = []
    
    for code, ex in sample:
        if ex == '沪':
            cur.execute("SELECT AVG(order_price) FROM l2_order WHERE code=? AND trade_date=? AND order_time BETWEEN ? AND ? AND order_price>0", (code, date_int, t0, t1))
        else:
            cur.execute("SELECT AVG(trade_price) FROM l2_trans WHERE code=? AND trade_date=? AND trade_time BETWEEN ? AND ? AND trade_price>0", (code, date_str, t0, t1))
        l_avg = cur.fetchone()[0] or 0
        
        if ex == '沪':
            r = ch.query("SELECT AVG(Price) FROM ngts_tick WHERE SecurityID='%s' AND TradeDate='%s' AND Price>0 AND TickTime BETWEEN '%s' AND '%s'" % (code, date_str, ch_t0, ch_t1))
        else:
            r = ch.query("SELECT AVG(TradePrice) FROM trans WHERE SecurityID='%s' AND TradeDate='%s' AND TradePrice>0 AND TradeTime BETWEEN '%s' AND '%s'" % (code, date_str, ch_t0, ch_t1))
        c_avg = (r.first_row[0] or 0)
        
        diff = abs(l_avg - c_avg)
        ok = diff < 0.05
        verify_ok = verify_ok and ok
        samples_str.append('%s %s:00 均价%.2f vs CH%.2f %s' % (code, h, l_avg, c_avg, 'OK' if ok else 'DEV%.3f'%diff))
    
    conn.close()
    
    lines = ['**L2一致性 %s**' % now.strftime('%m-%d %H:%M'), '']
    lines.append('均价抽样:')
    lines.extend(samples_str)
    lines.append('')
    
    gaps = []
    if verify_ok:
        conn = connect_compat(); cur2 = conn.cursor()
        for code, ex in ALL_23:
            cur2.execute("SELECT COUNT(*) FROM l2_order WHERE code=? AND trade_date=?", (code, date_int))
            l_cnt = cur2.fetchone()[0]
            if ex == '沪':
                r = ch.query("SELECT count() FROM ngts_tick WHERE SecurityID='%s' AND TradeDate='%s' AND Price>0" % (code, date_str))
            else:
                r = ch.query("SELECT count() FROM trans WHERE SecurityID='%s' AND TradeDate='%s' AND TradePrice>0" % (code, date_str))
            c_cnt = r.first_row[0] or 0
            ratio = l_cnt / max(c_cnt, 1)
            if ratio < 0.85 and c_cnt > 0:
                gaps.append((code, l_cnt, c_cnt))
        conn.close()
        
        if gaps:
            lines.append('缺口(%d):' % len(gaps))
            for c, l, r in gaps:
                lines.append('  %s: %d vs %d (缺%.0f%%)' % (c, l, r, (r-l)/r*100))
        else:
            lines.append('无缺口')
        color = 'yellow' if gaps else 'green'
    else:
        lines.append('价格不一致,跳过缺口检测')
        color = 'red'
    
    ch.close()
    
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {'title': {'tag': 'plain_text', 'content': 'L2一致性 [%s]' % ('OK' if verify_ok else 'FAIL')}, 'template': color},
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '\n'.join(lines)}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': '先验均价→后查缺口 | 交易时段每小时'}]}
            ]
        }
    }
    enqueue_webhook(WEBHOOK, json=card, source=__name__)
    return {'verify_ok': verify_ok, 'gaps': len(gaps)}

if __name__ == '__main__':
    r = run_consistency_check()
    print(r)
