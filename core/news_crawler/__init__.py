"""
新闻爬虫模块

功能：
- 财联社电报抓取
- 新闻过滤（持仓/监控池/热点板块）
- 飞书推送

使用示例：
    from core.news_crawler import CLSNewsCrawler, NewsFilter, NewsPusher
    
    # 方式1：简单使用
    from core.news_crawler import push_news_once
    push_news_once()
    
    # 方式2：完整控制
    crawler = CLSNewsCrawler()
    news = crawler.fetch_latest()
    
    filter_obj = NewsFilter()
    filtered = filter_obj.filter_news(news)
    
    pusher = NewsPusher()
    pusher.push_to_feishu(filtered)
"""

from core.news_crawler.cls_crawler import (
    CLSNewsCrawler,
    NewsItem,
    format_for_feishu,
    fetch_and_format,
    DEFAULT_KEYWORDS,
)

from core.news_crawler.news_filter import (
    NewsFilter,
    FilterConfig,
    filter_for_user,
    should_push,
)

from core.news_crawler.news_pusher import (
    NewsPusher,
    push_news_once,
    check_and_push,
    news_heartbeat_task,
)

__all__ = [
    # 爬虫
    'CLSNewsCrawler',
    'NewsItem',
    'format_for_feishu',
    'fetch_and_format',
    'DEFAULT_KEYWORDS',
    
    # 过滤
    'NewsFilter',
    'FilterConfig',
    'filter_for_user',
    'should_push',
    
    # 推送
    'NewsPusher',
    'push_news_once',
    'check_and_push',
    'news_heartbeat_task',
]

__version__ = '1.0.0'
__author__ = '童心'
