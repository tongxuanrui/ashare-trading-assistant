"""signals_summary → 每日扫描选股池:找出池内异常+全市场最强"""
import requests, os
API_KEY = os.getenv('REALTIME_NEWS_API_KEY','')
BASE = 'https://realtime-news.top/api'

def scan_pool_with_signals() -> dict:
    """signals_summary匹配股票池,返回池内异常和新候选"""
    from core.mqtt_config import get_subscription_snapshot
    pool = list(get_subscription_snapshot().stocks)
    
    try:
        r = requests.get(f'{BASE}/factor/signals_summary?api_key={API_KEY}', timeout=10)
        signals = r.json().get('signals', [])
    except:
        return {'pool_hits': [], 'top_new': []}
    
    # 池内命中
    pool_hits = [s for s in signals if s.get('stock_code','') in pool]
    
    # 池内命中按score排序
    pool_hits.sort(key=lambda s: abs(s.get('score',0)), reverse=True)
    
    # 全市场TOP20中不在池内的(潜在新候选)
    top_market = signals[:20]
    top_new = [s for s in top_market if s.get('stock_code','') not in pool]
    
    return {
        'pool_hits': [{
            'code': s.get('stock_code'),
            'name': s.get('name',''),
            'score': s.get('score',0),
            'direction': '偏多' if s.get('direction',0)==1 else '偏空',
            'supply_chain': s.get('supply_chain_signal',0),
            'sector_r': s.get('sector_resonance_30m',0),
            'sent_30m': s.get('news_sent_30m',0),
            'anomaly': s.get('anomaly_level','normal'),
        } for s in pool_hits[:10]],
        'top_new': [{
            'code': s.get('stock_code'),
            'name': s.get('name',''),
            'score': s.get('score',0),
            'supply_chain': s.get('supply_chain_signal',0),
            'industry': s.get('industry',''),
        } for s in top_new[:5]],
    }

if __name__ == '__main__':
    r = scan_pool_with_signals()
    print("池内情绪最强:")
    for s in r['pool_hits'][:5]:
        print(f"  {s['code']} {s['name']} score={s['score']:.3f} {s['direction']} supply={s['supply_chain']:.2f} sent30m={s['sent_30m']:+.2f}")
    print("\n全市场新候选(池外):")
    for s in r['top_new']:
        print(f"  {s['code']} {s['name']} score={s['score']:.3f} supply={s['supply_chain']:.2f} {s['industry']}")
