"""宏观指标获取"""
import requests, os
API_KEY = os.getenv('REALTIME_NEWS_API_KEY','')
BASE = 'https://realtime-news.top/api'

def get_macro():
    try:
        r = requests.get(f'{BASE}/factor/macro?api_key={API_KEY}', timeout=8)
        d = r.json()
        items = d.get('items',{})
        return {
            'sse': items.get('SSE',{}).get('pct', 0),
            'csi300': items.get('CSI300',{}).get('pct', 0),
            'hsi': items.get('HSI',{}).get('pct', 0),
            'sp500f': items.get('SP500F',{}).get('pct', 0),
        }
    except:
        return None  # data unavailable, don't fake zeros

if __name__ == '__main__':
    m = get_macro()
    print(f"上证{m['sse']:+.2f}% 沪深300{m['csi300']:+.2f}% 恒生{m['hsi']:+.2f}% 标普期货{m['sp500f']:+.2f}%")
