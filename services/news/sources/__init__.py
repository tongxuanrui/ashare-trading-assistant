"""
数据源模块入口
"""

from services.news.sources.base import (
    DataSource,
    RawData,
    DataSourceRegistry,
    register_source,
)
from services.news.sources.cls import CaiLianSheSource

__all__ = [
    'DataSource',
    'RawData',
    'DataSourceRegistry',
    'register_source',
    'CaiLianSheSource',
]
