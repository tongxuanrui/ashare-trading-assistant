"""
P0修复: 实时价格告警 + 扫描→K2.6→推送闭环 + K2.6超时修复
"""
import sys, os, requests, json
sys.path.insert(0, '.')


# ── 1. 实时价格告警（每心跳检查，不等扫描）──
from core.config_center import get_all_codes
from core.config_center import WEBHOOK
from core.notification_gateway import enqueue_webhook

PRICE_ALERT_CODES = get_all_codes()

# 冷却: 同股同方向60分钟
_alert_cooldown = {}

STOCK_NAMES = {
    '000762':'西藏矿业','002085':'万丰奥威','002261':'拓维信息',
    '002272':'川润股份','002896':'中大力德','002906':'华阳集团',
    '300170':'汉得信息','600010':'包钢股份','600118':'中国卫星',
    '600206':'有研新材','600536':'中国软件','600595':'中孚实业',
    '601899':'紫金矿业','603019':'中科曙光','000938':'紫光股份',
    '002709':'天赐材料','300339':'润和软件','600487':'亨通光电',
}

def check_price_alerts():
    from core.realtime_api import get_price_now
    from datetime import datetime
    import time
    
    alerts = []
    for code in PRICE_ALERT_CODES:
        p = get_price_now(code)
        if not p or not p.get('change'):
            continue
        chg = p['change']
        if abs(chg) < 3:
            continue
        
        # 冷却检查
        key = f'{code}_{"up" if chg > 0 else "down"}'
        now = time.time()
        if key in _alert_cooldown and now - _alert_cooldown[key] < 3600:
            continue
        _alert_cooldown[key] = now
        
        direction = '涨' if chg > 0 else '跌'
        alerts.append({
            'code': code, 'name': STOCK_NAMES.get(code, code), 'price': p['price'],
            'change': chg, 'direction': direction,
            'priority': 'high' if abs(chg) >= 5 else 'medium',
        })
    
    return alerts

def push_price_alerts(alerts):
    for a in alerts:
        color = 'red' if a['priority'] == 'high' else 'yellow'
        icon = '🔴' if a['direction'] == '跌' else '🟢'
        card = {
            'msg_type': 'interactive',
            'card': {
                'header': {
                    'title': {'tag': 'plain_text', 'content': f'{icon} {a["name"]}({a["code"]}) {a["direction"]}{abs(a["change"]):.1f}%'},
                    'template': color
                },
                'elements': [
                    {'tag': 'div', 'text': {'tag': 'lark_md', 'content': f'现价{a["price"]:.2f} | 振幅{abs(a["change"]):.1f}%'}},
                    {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': '价格告警 | 冷却60min'}]}
                ]
            }
        }
        enqueue_webhook(WEBHOOK, json=card, source=__name__)


# ── 2. 扫描→K2.6→推送 闭环 ──
def scan_and_feed_k26():
    """扫描高分股票→数据完整性校验→生成K2.6任务"""
    from core.breakout_scanner import scan_breakout_setup
    from core.k26_engine import K26Analyzer
    from core.realtime_api import get_price_now
    from core.data_integrity import check_data_integrity
    
    results = scan_breakout_setup(PRICE_ALERT_CODES)
    high = [r for r in results if r['score'] >= 6]
    
    tasks = []
    for r in high[:3]:
        code = r['code']
        
        # 数据完整性校验
        integrity = check_data_integrity(code)
        if integrity['status'] == 'HALT':
            # 数据不足，不推分析，推警告
            import requests
            enqueue_webhook(WEBHOOK, json={
                'msg_type': 'text',
                'content': {'text': '%s 数据完整度%d%%，强制熔断不分析: %s' % (
                    code, integrity['score'], '; '.join(integrity['issues']))}
            })
            continue
        elif integrity['status'] == 'WARN':
            # 标记警告但继续
            print('WARN: %s integrity %d%%' % (code, integrity['score']))
        a = K26Analyzer(code)
        rt = get_price_now(code)
        price = rt['price'] if rt and rt.get('price') else r['price']
        
        task = f"""分析{code}做T机会。扫描得分{r['score']}分。
数据: 价{price} MA20={r['ma20']} {r['signals']} L2={r['l2_total']:+.0f}w 板块{r['sector']}
童心:超短做T/数据驱动/风险第一。
输出:方向/价位/仓位%/止损/理由。不查数据。"""
        
        tasks.append({
            'code': code,
            'name': r.get('name', code),
            'score': r['score'],
            'task': task,
            'signals': r['signals'],
        })
    
    # 推送扫描结果（K2.6分析由主会话sessions_spawn）
    if tasks:
        lines = ['**突破蓄力扫描**']
        for t in tasks:
            lines.append(f"{t['code']} {t['score']}分 [{t['signals']}]")
        enqueue_webhook(WEBHOOK, json={
            'msg_type': 'text', 'content': {'text': '\n'.join(lines)}
        })
    
    return tasks


# ── 3. K2.6超时修复 ──
K26_SAFE_TASK_TEMPLATE = """{task}

协作模式:
- 你分析给的数据 → 输出结论
- 数据不够 → 【REQUEST: 需要什么数据】→ 我会立刻查了给你
- 我回复: 【DATA-RESPONSE: 查到的数据】或【DATA-MISSING: 为什么没查到】
- 不要自己搜网页或写代码（你没有数据库访问权限）"""

def build_k26_safe_task(task_text: str) -> dict:
    """安全的K2.6持久对话任务"""
    return {
        'mode': 'session',  # 持久会话，支持REQUEST多轮
        'model': 'moonshot/kimi-k2.6',
        'thinking': 'high',
        'runTimeoutSeconds': 120,
        'task': K26_SAFE_TASK_TEMPLATE.format(task=task_text),
    }


if __name__ == '__main__':
    # 测试价格告警
    alerts = check_price_alerts()
    print(f'Price alerts: {len(alerts)}')
    if alerts:
        push_price_alerts(alerts)
    
    # 测试扫描
    tasks = scan_and_feed_k26()
    print(f'Breakout tasks: {len(tasks)}')
    for t in tasks:
        print(f"  {t['code']}: {t['score']}分 {t['signals']}")
