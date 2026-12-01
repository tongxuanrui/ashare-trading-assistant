"""
核心模块入口
"""

from services.news.core.base_source import BaseSource
from services.news.core.base_cleaner import BaseCleaner
from services.news.core.base_crawler import BaseCrawler

__all__ = [
    'BaseSource',
    'BaseCleaner',
    'BaseCrawler',
]
