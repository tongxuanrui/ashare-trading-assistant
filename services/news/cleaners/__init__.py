"""
数据清洗器模块入口
"""

from services.news.cleaners.base import DataCleaner
from services.news.cleaners.cls import CLSDataCleaner

__all__ = [
    'DataCleaner',
    'CLSDataCleaner',
]
