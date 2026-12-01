"""
盘后回退验证 — 每天15:30自动计算K2.6推荐准确率
"""
import sqlite3, sys, requests, json
from datetime import datetime
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook

sys.path.insert(0, '.')
from core.database import DB_PATH

def verify_today_accuracy():
    """验证今日K2.6推荐准确率"""
    from core.realtime_api import get_price_now
    from core.sandbox import get_sandbox_stats
    
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    
    today = datetime.now().strftime('%Y-%m-%d')
    
    # 1. 获取今日所有模拟交易推荐
    cur.execute("""SELECT code, name, action, price, stop_loss, target, 
        confidence, reason, source, trade_date 
        FROM simulated_trades 
        WHERE trade_date=? AND status='pending'
        ORDER BY id""", (today,))
    
    trades = cur.fetchall()
    
    if not trades:
        # 检查是否有今天的新记录
        cur.execute("SELECT COUNT(*) FROM simulated_trades WHERE trade_date=?", (today,))
        cnt = cur.fetchone()[0]
        return {'trades': 0, 'message': '今日%d条推荐(可能已结算)' % cnt if cnt > 0 else '今日无K2.6推荐'}
    
    results = []
    for code, name, action, price, stop, target, conf, reason, source, dt in trades:
        rt = get_price_now(code.replace('.SH','').replace('.SZ',''))
        if not rt:
            continue
        
        current = rt['price']
        change = (current - price) / price * 100
        
        # 判断推荐是否正确
        if action == 'buy':
            correct = change > 0  # 买入推荐，涨了就对了
        else:
            correct = change < 0  # 卖出推荐，跌了就对了
        
        # 判断止损/止盈是否触发
        hit_stop = current <= stop if stop else False
        hit_target = current >= target if target else False
        
        # 更新交易记录
        cur.execute("""UPDATE simulated_trades SET
            actual_exit=?, pnl_pct=?, hit_stop=?, hit_target=?, status='closed'
            WHERE code=? AND trade_date=?""",
            (current, round(change, 2), int(hit_stop), int(hit_target), code, dt))
        
        results.append({
            'code': code, 'name': name, 'action': action,
            'entry': price, 'current': current, 'change': change,
            'correct': correct, 'hit_stop': hit_stop, 'hit_target': hit_target,
            'confidence': conf,
        })
    
    conn.commit()
    
    # Calculate accuracy
    total = len(results)
    correct = sum(1 for r in results if r['correct'])
    accuracy = correct / total * 100 if total > 0 else 0
    
    # Also get sandbox stats
    stats = get_sandbox_stats()
    
    # Push report
    lines = ['**盘后回退验证 %s**' % today]
    lines.append('今日推荐: %d笔 | 正确: %d/%d (%d%%)' % (total, correct, total, accuracy))
    lines.append('')
    
    for r in sorted(results, key=lambda x: abs(x['change']), reverse=True):
        icon = '✅' if r['correct'] else '❌'
        lines.append('%s %s %s: %.2f→%.2f (%+.1f%%) [信心%d]' % (
            icon, r['name'], r['action'], r['entry'], r['current'], r['change'], r['confidence']))
        if r['hit_target']:
            lines.append('  → 止盈触发!')
        elif r['hit_stop']:
            lines.append('  → 止损触发!')
    
    lines.append('')
    lines.append('沙盒累计: %d笔 | 已结算: %d笔' % (stats.get('total_trades', 0), stats.get('closed_trades', 0)))
    
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {
                'title': {'tag': 'plain_text', 'content': '盘后验证 [%d%%]' % accuracy},
                'template': 'green' if accuracy >= 60 else ('yellow' if accuracy >= 40 else 'red')
            },
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '\n'.join(lines)}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': '每日15:30自动 | 准确率<60%需复盘优化'}]}
            ]
        }
    }
    enqueue_webhook(WEBHOOK, json=card, source=__name__)
    
    conn.close()
    return {'trades': total, 'accuracy': accuracy, 'correct': correct}


if __name__ == '__main__':
    result = verify_today_accuracy()
    print(json.dumps(result, ensure_ascii=False, indent=2))
