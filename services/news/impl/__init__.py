"""
实现模块入口
"""

# 数据源
from services.news.impl.sources.cls import CaiLianSheSource

# 清洗器
from services.news.cleaners.cls import CLSDataCleaner

# 爬虫
from services.news.impl.crawlers.cls import CaiLianSheCrawler, CLSNewsCrawler

# 过滤器
from services.news.impl.filters.default import DefaultNewsFilter

# 存储
from services.news.impl.repositories.memory import MemoryRepository
from services.news.impl.repositories.db import DatabaseRepository

# 推送
from services.news.impl.pushers.feishu import FeishuPusher, ConsolePusher

__all__ = [
    # 数据源
    'CaiLianSheSource',
    
    # 清洗器
    'CLSDataCleaner',
    
    # 爬虫
    'CaiLianSheCrawler',
    'CLSNewsCrawler',
    
    # 过滤器
    'DefaultNewsFilter',
    
    # 存储
    'MemoryRepository',
    'DatabaseRepository',
    
    # 推送
    'FeishuPusher',
    'ConsolePusher',
]
