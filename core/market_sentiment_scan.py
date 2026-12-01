"""全市场情绪异常扫描 → 心跳监控用(交易时段每10分钟)"""
import requests, os
from typing import List, Dict
from core.notification_gateway import enqueue_webhook

API_KEY = os.getenv('REALTIME_NEWS_API_KEY','')
API_BASE = 'https://realtime-news.top/api'
WEBHOOK = None


def scan_market_signals() -> Dict:
    """扫描全市场情绪异常，匹配股票池"""
    from core.mqtt_config import get_subscription_snapshot
    pool = list(get_subscription_snapshot().stocks)
    
    try:
        r = requests.get(f'{API_BASE}/factor/signals_summary?api_key={API_KEY}', timeout=10)
        signals = r.json().get('signals', [])
    except:
        return {'hits': [], 'alerts': 0}
    
    hits = [s for s in signals if s.get('stock_code','') in pool]
    alerts = [s for s in hits if s.get('anomaly_level') == 'alert' or abs(s.get('score',0)) > 0.3]
    
    return {
        'hits': hits,
        'alerts': alerts,
        'total_market': len(signals),
        'pool_hit': len(hits),
    }


def check_and_alert():
    """检查情绪异常并推送告警"""
    result = scan_market_signals()
    alerts = result['alerts']
    
    if not alerts:
        return {'pushed': False}
    
    lines = [f"**情绪异常告警** 全市场{result['total_market']}只异常, 池内{result['pool_hit']}只命中\n"]
    for s in alerts[:5]:
        code = s.get('stock_code','')
        name = s.get('name','')
        score = s.get('score', 0)
        direction = '偏多' if s.get('direction',0) == 1 else '偏空'
        supply = s.get('supply_chain_signal', 0)
        lines.append(f"[{direction}] {code} {name} score={score:.2f}" + 
                     (f" 产业链信号={supply:.2f}" if abs(supply) > 0.05 else ""))
    
    enqueue_webhook(WEBHOOK, json={'msg_type': 'text', 'content': {'text': '\n'.join(lines[:10])}}, source=__name__)
    return {'pushed': True, 'alerts': len(alerts)}


if __name__ == '__main__':
    r = check_and_alert()
    print(r)
