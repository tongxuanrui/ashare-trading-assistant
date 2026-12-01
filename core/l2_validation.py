"""
每晚20:00 L2数据一致性校验: SQLite vs ClickHouse
"""
import requests, json
from datetime import datetime
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook

from core.database import DB_PATH

CODES = [
    '000762','002085','002261','002272','002896','002906','300170','600010',
    '600118','600206','600536','600595','601899','603019',
    '000938','002709','300339','600487'
]

def run_daily_l2_comparison():
    """SQLite vs ClickHouse L2数据对比"""
    now = datetime.now().strftime('%Y-%m-%d %H:%M')
    today = datetime.now().strftime('%Y%m%d')
    pg_date = datetime.now().strftime('%Y-%m-%d')
    
    # 1. SQLite本地数据
    from core.l2_pg import fetchone
    sqlite_stats = {}
    for code in CODES:
        r = fetchone(
            "SELECT COUNT(*),SUM(order_volume*order_price) FROM l2_order "
            "WHERE code=%s AND trade_date=%s",
            (code, pg_date),
        )
        sqlite_stats[code] = {'rows': r[0] or 0, 'amount': (r[1] or 0) / 10000}
    
    total_sqlite_rows = sum(s['rows'] for s in sqlite_stats.values())
    total_sqlite_amount = sum(s['amount'] for s in sqlite_stats.values())
    
    # 2. ClickHouse远程数据
    ch_stats = {}
    ch_error = None
    try:
        import clickhouse_connect
        import os
        ch_host = os.getenv('CLICKHOUSE_HOST', 'localhost')
        ch_port = int(os.getenv('CLICKHOUSE_PORT', '8123'))
        ch_user = os.getenv('CLICKHOUSE_USER', 'hisdata127')
        ch_pass = os.getenv('CLICKHOUSE_PASSWORD', '')
        ch_db = os.getenv('CLICKHOUSE_DB', 'share')
        if not ch_pass:
            logger.warning('CLICKHOUSE_PASSWORD 环境变量未设置，尝试使用默认配置')
            ch_pass = os.getenv('CLICKHOUSE_PWD', '')
        ch = clickhouse_connect.get_client(
            host=ch_host, port=ch_port,
            username=ch_user, password=ch_pass, database=ch_db)
        
        for code in CODES:
            try:
                r = ch.query(f"""
                    SELECT count(), 
                        arraySum(arrayMap(x->x/10000, BuyTurnover)) + 
                        arraySum(arrayMap(x->x/10000, SellTurnover)) as total_amount
                    FROM flow WHERE SecurityID='{code}' AND TradeDate='{today}'
                """)
                row = r.first_row
                ch_stats[code] = {'rows': row[0] or 0, 'amount': row[1] or 0}
            except:
                ch_stats[code] = {'rows': -1, 'amount': -1}
        
        ch.close()
    except Exception as e:
        ch_error = str(e)[:100]
    
    # 3. 对比分析
    issues = []
    detail_lines = []
    for code in CODES:
        s = sqlite_stats[code]
        c = ch_stats.get(code, {'rows': -1, 'amount': -1})
        
        # 行数对比（SQLite是逐笔，CH是分钟聚合，不能直接比行数）
        # 金额对比（主要指标）
        s_amt = s['amount']
        c_amt = c['amount'] if c['amount'] > 0 else 0
        
        status = '✅'
        if c_amt > 0 and s_amt > 0:
            diff_pct = abs(s_amt - c_amt) / max(c_amt, 1) * 100
            if diff_pct > 20:
                status = '⚠️'
                issues.append('%s金额偏差%.0f%%' % (code, diff_pct))
        elif s_amt == 0 and c_amt > 0:
            status = '❌'
            issues.append('%s: SQLite无数据但CH有' % code)
        elif s_amt > 0 and c_amt == 0:
            status = '⚠️'
            issues.append('%s: SQLite有数据但CH无' % code)
        
        detail_lines.append('%s SQLite:%.0fw CH:%.0fw' % (status, s_amt, c_amt))
    
    # 4. 推送报告
    health = 'PASS' if len(issues) == 0 else 'ISSUES(%d)' % len(issues)
    color = 'green' if len(issues) == 0 else ('yellow' if len(issues) <= 3 else 'red')
    
    lines = ['**L2数据校验 %s [%s]**' % (now, health)]
    lines.append('SQLite总计: %d行 %.0fw | CH总计: %d行 %.0fw' % (
        total_sqlite_rows, total_sqlite_amount,
        sum(c['rows'] for c in ch_stats.values() if c['rows'] > 0),
        sum(c['amount'] for c in ch_stats.values() if c['amount'] > 0)))
    if ch_error:
        lines.append('CH连接: ❌ %s' % ch_error[:80])
    lines.append('')
    lines.extend(detail_lines[:10])
    if len(detail_lines) > 10:
        lines.append('...(共%d只)' % len(detail_lines))
    lines.append('')
    lines.append('问题: ' + ('无' if not issues else '; '.join(issues)))
    
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {
                'title': {'tag': 'plain_text', 'content': 'L2数据校验 [%s]' % health},
                'template': color
            },
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '\n'.join(lines)}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': '每晚20:00自动 | SQLite vs ClickHouse'}]}
            ]
        }
    }
    enqueue_webhook(WEBHOOK, json=card, source=__name__)
    return {'issues': len(issues), 'total': len(CODES)}

if __name__ == '__main__':
    result = run_daily_l2_comparison()
    print(json.dumps(result, ensure_ascii=False))
