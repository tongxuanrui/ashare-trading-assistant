"""Memory Nudge — 移植自 Hermes 的主动记忆推送
定时检查是否有值得提醒的历史场景
"""
import sys, os, sqlite3, requests
from datetime import datetime, timedelta
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook

sys.path.insert(0, '.')

from core.database import DB_PATH

def check_nudges(owner='default'):
    """检查需要推送的Nudge"""
    nudges = []
    now = datetime.now()
    
    # 1. 检查止损逼近（持仓中距离止损<3%）
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    from core.l2_pg import fetchall
    holding_rows = fetchall(
        """SELECT code,name,total_after,cost_price,stop_loss
           FROM holdings WHERE owner=%s AND total_after<>0
           AND stop_loss IS NOT NULL""",
        (owner,),
    )
    held_codes = {str(row[0]).split(".")[0] for row in holding_rows}
    for code, name, shares, cost, stop in holding_rows:
        from core.realtime_api import get_price_now
        p = get_price_now(code.replace('.SH','').replace('.SZ',''))
        if p and p.get('price'):
            dist = (p['price'] - stop) / stop * 100
            if 0 < dist < 3:
                nudges.append({
                    'type': 'stop_near',
                    'msg': '%s距止损%.2f仅%.1f%%，注意风险！' % (name, stop, dist),
                    'priority': 'high',
                })
    
    # 2. 检查有历史场景但未关注的信号
    cur.execute("""SELECT DISTINCT code, name, result, result_detail 
        FROM stock_scenarios WHERE result='up' AND confidence>=70
        ORDER BY id DESC LIMIT 3""")
    for code, name, result, detail in cur.fetchall():
        # 检查当前是否持有
        if code.replace('.SH','').replace('.SZ','') not in held_codes:
            # 没持有但历史上出现过好结果 → Nudge
            nudges.append({
                'type': 'opportunity',
                'msg': '%s曾出现类似场景→%s，当前未持仓' % (name, detail),
                'priority': 'medium',
            })
    
    conn.close()
    return nudges


def push_nudge(nudge):
    """推送Nudge到飞书"""
    if nudge['priority'] == 'high':
        title = '🔔 重要提醒'
        color = 'red'
    else:
        title = '💡 机会提示'
        color = 'blue'
    
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {'title': {'tag': 'plain_text', 'content': title}, 'template': color},
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': nudge['msg']}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': 'Hermes Memory Nudge | 自动推送'}]}
            ]
        }
    }
    return enqueue_webhook(WEBHOOK, json=card, source=__name__).status_code == 200


if __name__ == '__main__':
    nudges = check_nudges()
    print('%d nudges found' % len(nudges))
    for n in nudges:
        print('  [%s] %s' % (n['priority'], n['msg']))
        push_nudge(n)
