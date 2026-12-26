# -*- coding: utf-8 -*-
"""
市场情绪+新闻因子 独立模块 — 调用realtime-news.top API
三个端点合一, 可插拔, 不依赖v5.2
"""
import json, os, urllib.request
from typing import Dict, List

API_KEY = os.getenv('REALTIME_NEWS_API_KEY', '').strip()
BASE = 'https://realtime-news.top/api'

def get_sentiment_rank(limit: int = 100) -> Dict[str, int]:
    """全市场情绪排名 {6位code: rank}"""
    if not API_KEY:
        return {}
    try:
        url = f"{BASE}/factor/signals_summary?api_key={API_KEY}&limit={limit}"
        resp = urllib.request.urlopen(url, timeout=10)
        data = json.loads(resp.read())
        rank = {}
        for i, s in enumerate(data.get('signals', [])):
            code = s.get('stock_code', '')
            if code: rank[code] = i + 1
        return rank
    except: return {}

def get_stock_factor(code: str) -> Dict:
    """个股情绪因子 {sentiment_score, news_impact, sector_resonance}"""
    if not API_KEY:
        return {}
    try:
        url = f"{BASE}/factor/{code}?api_key={API_KEY}"
        resp = urllib.request.urlopen(url, timeout=10)
        return json.loads(resp.read())
    except: return {}

def get_sector_heat() -> List[Dict]:
    """板块情绪热度 [{sector, heat_score}]"""
    if not API_KEY:
        return []
    try:
        url = f"{BASE}/factor/sector_heat?api_key={API_KEY}"
        resp = urllib.request.urlopen(url, timeout=10)
        data = json.loads(resp.read())
        return data if isinstance(data, list) else data.get('sectors', data.get('heat', []))
    except: return []

def get_market_mood() -> str:
    """全市场情绪: 偏多/偏空/中性"""
    ranks = get_sentiment_rank(200)
    if not ranks: return '中性(无数据)'
    return f"偏多(追踪{len(ranks)}只)" if len(ranks) > 80 else "偏空"

def quick_sentiment_report() -> str:
    """一行调所有, 返回文本摘要"""
    mood = get_market_mood()
    heat = get_sector_heat()
    hot = [h.get('sector_name', h.get('sector', '')) for h in heat[:3]] if heat else []
    return f"[情绪] {mood} | 热点: {', '.join(hot) if hot else '无'}"

if __name__ == '__main__':
    print(quick_sentiment_report())
