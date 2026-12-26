# -*- coding: utf-8 -*-
"""
新闻模块 v6 — realtime-news.top API 完整封装
参数: start_date/end_date (YYYY-MM-DD HH:MM:SS), is_important=1, limit=500
策略: 满500条自动折半递归 → 不丢任何重点新闻
"""
import json, os, time
import requests
from datetime import datetime, timedelta
from typing import Dict, List, Optional

API_KEY = os.getenv('REALTIME_NEWS_API_KEY', '').strip()
BASE = 'https://realtime-news.top/api'


def _fetch(params: dict) -> List[Dict]:
    """单次API请求, 自动重试"""
    if not API_KEY:
        return []
    for attempt in range(3):
        try:
            r = requests.get(f"{BASE}/quant/news", params=params, timeout=15)
            if r.status_code == 200:
                data = r.json()
                return data if isinstance(data, list) else []
            elif r.status_code == 429:
                time.sleep(2 ** attempt)
        except:
            time.sleep(1)
    return []


def _fetch_range(start_dt: datetime, end_dt: datetime) -> List[Dict]:
    """递归折半: 返回满500就分割时间窗口重查"""
    params = {
        'api_key': API_KEY,
        'limit': 500,
        'is_important': 1,
        'start_date': start_dt.strftime('%Y-%m-%d %H:%M:%S'),
        'end_date': end_dt.strftime('%Y-%m-%d %H:%M:%S'),
    }
    data = _fetch(params)
    
    if len(data) < 500:
        return data
    
    # 满500 → 折半
    mid = start_dt + (end_dt - start_dt) / 2
    left = _fetch_range(start_dt, mid)
    right = _fetch_range(mid, end_dt)
    
    # 去重合并
    seen = set()
    merged = []
    for n in left + right:
        nid = n.get('id', '') or n.get('title', '')[:30]
        if nid not in seen:
            seen.add(nid)
            merged.append(n)
    return merged


def get_market_news(limit: int = 500) -> List[Dict]:
    """获取最新重点新闻 — daemon调用, 向后兼容"""
    end = datetime.now()
    start = end - timedelta(minutes=30)  # daemon每15分钟跑一次，窗口扩大防漏
    params = {
        'api_key': API_KEY,
        'limit': limit,
        'is_important': 1,
        'start_date': start.strftime('%Y-%m-%d %H:%M:%S'),
        'end_date': end.strftime('%Y-%m-%d %H:%M:%S'),
    }
    return _fetch(params)


def get_market_news_range(start_str: str, end_str: str) -> List[Dict]:
    """按时间范围查重点新闻 — 递归折半不漏"""
    start_dt = datetime.strptime(start_str, '%Y-%m-%d %H:%M:%S')
    end_dt = datetime.strptime(end_str, '%Y-%m-%d %H:%M:%S')
    return _fetch_range(start_dt, end_dt)


def get_market_news_all(limit: int = 500) -> List[Dict]:
    """获取最新全部新闻(含非重点) — 保留兼容"""
    if not API_KEY:
        return []
    try:
        r = requests.get(f"{BASE}/quant/news", 
                         params={'api_key': API_KEY, 'limit': limit},
                         timeout=10)
        data = r.json() if r.status_code == 200 else []
        return data if isinstance(data, list) else []
    except:
        return []


def get_stock_news(code: str, limit: int = 10) -> List[Dict]:
    """获取个股相关新闻"""
    params = {'api_key': API_KEY, 'stock_code': code, 'limit': limit}
    return _fetch(params)


def format_news_brief(news_list: List[Dict], top_n: int = 50, important_only: bool = True) -> str:
    """格式化新闻摘要"""
    if important_only:
        news_list = [n for n in news_list if n.get('is_important') in (1, '1', True)]
    
    lines = ["[重点新闻]"]
    for n in news_list[:top_n]:
        t = (n.get('time', '') or '')[:16]
        title = n.get('title', '')
        source = n.get('source', '')
        line = f"  [{t}] {title}"
        if source:
            line += f" [{source}]"
        lines.append(line)
    return '\n'.join(lines) if len(lines) > 1 else "无重点新闻"


def push_morning_news():
    """早盘新闻全流程"""
    if not API_KEY:
        return 0
    from core.feishu_bot import send_text_message
    
    end = datetime.now()
    start = end - timedelta(hours=18)  # 昨天收盘到现在
    news = _fetch_range(start, end)
    
    # 逐条推送
    for n in news:
        t = (n.get('time', '') or '')[:16]
        title = n.get('title', '')
        source = n.get('source', '')
        msg = f"[{t}] {title}"
        if source:
            msg += f" [{source}]"
        send_text_message(msg)
    
    from datetime import datetime as dt
    summary = f"[早盘新闻归纳 {dt.now().strftime('%m-%d')}]\n{len(news)}条重点新闻"
    send_text_message(summary)
    return len(news)
