"""
财联社爬虫

组合 Source + Cleaner
"""

from services.news.core import BaseCrawler
from services.news.registry import register_crawler
from services.news.impl.sources.cls import CaiLianSheSource
from services.news.impl.cleaners.cls import CLSDataCleaner


@register_crawler
class CaiLianSheCrawler(BaseCrawler):
    """财联社电报爬虫"""
    
    name = "财联社电报"
    source = "cls"
    source_class = CaiLianSheSource
    cleaner_class = CLSDataCleaner


# 兼容旧名称
CLSNewsCrawler = CaiLianSheCrawler
