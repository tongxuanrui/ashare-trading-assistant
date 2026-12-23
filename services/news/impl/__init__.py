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


def __getattr__(name):
    # 离线模型不应在导入时初始化历史数据库、行情客户端或消息队列。
    if name == "DatabaseRepository":
        from services.news.impl.repositories.db import DatabaseRepository
        return DatabaseRepository
    if name in {"FeishuPusher", "ConsolePusher"}:
        from services.news.impl.pushers import feishu
        return getattr(feishu, name)
    raise AttributeError(name)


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
