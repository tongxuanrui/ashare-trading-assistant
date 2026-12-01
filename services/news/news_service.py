"""
统一新闻服务层
遵循数据源配置规范：优先数据库 → API获取 → 存入数据库 → 返回数据
"""

import os
import sys
from datetime import datetime, timedelta
from typing import List, Dict, Optional

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.news.realtime_news_api import RealtimeNewsAPI, NewsItem
from core.database import get_conn, save_news_batch


def get_news_from_db(keywords: List[str] = None, hours: int = 24, limit: int = 50) -> List[Dict]:
    """从数据库获取新闻"""
    try:
        with get_conn() as conn:
            # 构建查询
            sql = """
                SELECT * FROM news_records 
                WHERE publish_time >= datetime('now', '-{} hours')
                AND is_pushed = 0
                ORDER BY publish_time DESC 
                LIMIT {}
            """.format(hours, limit)
            
            rows = conn.execute(sql).fetchall()
            
            news_list = []
            for row in rows:
                news = dict(row)
                # 如果有关键词，进行过滤
                if keywords:
                    text = news.get('title', '') + news.get('content', '')
                    if not any(kw in text for kw in keywords):
                        continue
                news_list.append(news)
            
            return news_list
    except Exception as e:
        print(f"从数据库获取新闻失败: {e}")
        return []


def fetch_and_save_from_api(hours: int = 24, limit: int = 100) -> List[NewsItem]:
    """从API获取新闻并保存到数据库"""
    try:
        api = RealtimeNewsAPI()
        items = api.fetch_news(limit=limit, hours_back=hours)
        
        if not items:
            return []
        
        # 转换为数据库格式
        news_data = []
        for item in items:
            news_data.append({
                'source': item.source or '财联社',
                'source_id': item.id,
                'title': item.title,
                'content': item.content,
                'url': item.url,
                'publish_time': item.publish_time,
                'sentiment': item.sentiment or 'neutral',
                'related_stocks': ','.join(item.related_stocks) if item.related_stocks else '',
                'keywords': ','.join(item.keywords) if item.keywords else ''
            })
        
        # 批量保存到数据库
        result = save_news_batch(news_data)
        print(f"API获取并保存: {result}")
        
        return items
    except Exception as e:
        print(f"从API获取新闻失败: {e}")
        return []


def get_news_for_analysis(
    keywords: List[str] = None,
    hours: int = 24,
    limit: int = 50,
    force_refresh: bool = False
) -> List[Dict]:
    """
    统一新闻获取入口
    
    流程：
    1. 优先从数据库获取
    2. 数据库无数据或force_refresh=True → 调用API获取
    3. API获取后存入数据库
    4. 返回数据库中的数据
    
    Args:
        keywords: 关键词列表，用于过滤
        hours: 时间范围（小时）
        limit: 返回数量限制
        force_refresh: 是否强制刷新（重新调用API）
    
    Returns:
        新闻列表（来自数据库）
    """
    # 步骤1：尝试从数据库获取
    if not force_refresh:
        db_news = get_news_from_db(keywords=keywords, hours=hours, limit=limit)
        if db_news:
            print(f"从数据库获取到 {len(db_news)} 条新闻")
            return db_news
        print("数据库无数据，准备从API获取...")
    
    # 步骤2：从API获取
    api_items = fetch_and_save_from_api(hours=hours, limit=max(limit, 100))
    
    if not api_items:
        print("API获取失败，返回空列表")
        return []
    
    # 步骤3：再次从数据库获取（已包含新数据）
    db_news = get_news_from_db(keywords=keywords, hours=hours, limit=limit)
    print(f"最终从数据库返回 {len(db_news)} 条新闻")
    
    return db_news


def search_news_by_keywords(
    keywords: List[str],
    hours: int = 24,
    limit: int = 20
) -> List[Dict]:
    """
    按关键词搜索新闻（对外接口）
    
    使用示例：
        news = search_news_by_keywords(['伊朗', '石油', '和谈'], hours=24)
    """
    return get_news_for_analysis(keywords=keywords, hours=hours, limit=limit)


# 便捷函数
def get_recent_news(hours: int = 2, limit: int = 20) -> List[Dict]:
    """获取最近新闻（无关键词过滤）"""
    return get_news_for_analysis(keywords=None, hours=hours, limit=limit)


def get_high_impact_news(min_score: int = 60, hours: int = 24) -> List[Dict]:
    """获取高影响力新闻"""
    try:
        with get_conn() as conn:
            rows = conn.execute(
                """SELECT * FROM news_records 
                   WHERE impact_score >= ? 
                   AND publish_time >= datetime('now', '-{} hours')
                   ORDER BY impact_score DESC, publish_time DESC
                   LIMIT 20""".format(hours),
                (min_score,)
            ).fetchall()
            return [dict(r) for r in rows]
    except Exception as e:
        print(f"获取高影响新闻失败: {e}")
        return []


if __name__ == '__main__':
    # 测试
    print("=== 测试新闻服务 ===")
    
    # 测试1：搜索美伊相关新闻
    print("\n1. 搜索美伊相关新闻:")
    news = search_news_by_keywords(['伊朗', '美国', '和谈'], hours=24, limit=10)
    for i, n in enumerate(news[:5], 1):
        print(f"{i}. [{n.get('source')}] {n.get('title')}")
    
    # 测试2：获取最近新闻
    print("\n2. 获取最近新闻:")
    recent = get_recent_news(hours=2, limit=5)
    for i, n in enumerate(recent, 1):
        print(f"{i}. [{n.get('source')}] {n.get('title')}")
