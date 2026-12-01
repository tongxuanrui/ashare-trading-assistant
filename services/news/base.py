"""
爬虫基类 - 所有数据源爬虫必须继承此类

设计原则：
1. 统一接口：所有爬虫实现相同的 fetch() 方法
2. 职责分离：Source(获取) + Cleaner(清洗) + Crawler(组合)
3. 结果标准化：返回 CrawlerResult 对象
4. 错误处理：内置重试和日志
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Dict, Optional, Callable, Type
import logging
import time
import hashlib

from services.news.sources.base import DataSource, DataSourceRegistry
from services.news.cleaners.base import DataCleaner

logger = logging.getLogger(__name__)


@dataclass
class CrawlerResult:
    """标准化爬虫结果"""
    source: str                          # 来源标识：cls/eastmoney/ths等
    title: str                           # 标题
    content: str = ""                    # 内容摘要
    url: str = ""                        # 原文链接
    publish_time: Optional[datetime] = None  # 发布时间
    stock_codes: List[str] = field(default_factory=list)  # 关联股票代码
    tags: List[str] = field(default_factory=list)         # 标签：政策/业绩/并购等
    sentiment: str = "neutral"           # 情感：positive/negative/neutral
    impact_score: int = 50               # 影响力评分 0-100
    raw_data: Dict = field(default_factory=dict)  # 原始数据（备用）
    
    @property
    def id(self) -> str:
        """生成唯一ID，用于去重"""
        content_hash = hashlib.md5(f"{self.source}:{self.title}".encode()).hexdigest()[:12]
        return content_hash
    
    def to_dict(self) -> Dict:
        """转换为字典，用于数据库存储"""
        return {
            'id': self.id,
            'source': self.source,
            'title': self.title,
            'content': self.content,
            'url': self.url,
            'publish_time': self.publish_time.isoformat() if self.publish_time else None,
            'stock_codes': ','.join(self.stock_codes),
            'tags': ','.join(self.tags),
            'sentiment': self.sentiment,
            'impact_score': self.impact_score,
        }


class BaseCrawler(ABC):
    """
    爬虫基类
    
    新架构：Source(获取) + Cleaner(清洗) + Crawler(组合)
    
    子类必须定义：
    - name: 爬虫名称
    - source: 来源标识
    - source_class: DataSource 子类
    - cleaner_class: DataCleaner 子类
    """
    
    # 子类必须定义
    name: str = ""           # 爬虫名称：财联社
    source: str = ""         # 来源标识：cls
    source_class: Type[DataSource] = None    # 数据源类
    cleaner_class: Type[DataCleaner] = None  # 清洗器类
    
    def __init__(self):
        self.logger = logging.getLogger(f"{__name__}.{self.source}")
        
        # 初始化 source 和 cleaner
        if self.source_class:
            self.source = self.source_class()
        else:
            raise ValueError(f"{self.__class__.__name__} 必须定义 source_class")
        
        if self.cleaner_class:
            self.cleaner = self.cleaner_class()
        else:
            raise ValueError(f"{self.__class__.__name__} 必须定义 cleaner_class")
    
    def fetch(self, **kwargs) -> List[CrawlerResult]:
        """
        获取数据 - 组合 Source + Cleaner
        
        流程：Source.fetch_raw() -> Cleaner.clean() -> List[CrawlerResult]
        """
        # 1. 获取原始数据
        raw_data_list = self.source.fetch_raw_with_retry(**kwargs)
        
        # 2. 清洗数据
        results = self.cleaner.clean(raw_data_list)
        
        self.logger.info(f"[{self.source}] 获取 {len(results)} 条")
        return results
    
    def fetch_with_retry(self, **kwargs) -> List[CrawlerResult]:
        """带重试的获取（由Source处理重试）"""
        return self.fetch(**kwargs)
    



class CrawlerRegistry:
    """
    爬虫注册表 - 管理所有爬虫
    
    使用方式：
        @register_crawler
        class MyCrawler(BaseCrawler):
            name = "我的爬虫"
            source = "my"
    """
    
    _crawlers: Dict[str, type] = {}
    
    @classmethod
    def register(cls, crawler_class: type):
        """注册爬虫"""
        if not issubclass(crawler_class, BaseCrawler):
            raise ValueError(f"{crawler_class} 必须继承 BaseCrawler")
        cls._crawlers[crawler_class.source] = crawler_class
        logger.info(f"注册爬虫: {crawler_class.source} -> {crawler_class.name}")
        return crawler_class
    
    @classmethod
    def get(cls, source: str) -> Optional[type]:
        """获取爬虫类"""
        return cls._crawlers.get(source)
    
    @classmethod
    def get_all(cls) -> Dict[str, type]:
        """获取所有爬虫"""
        return cls._crawlers.copy()
    
    @classmethod
    def create(cls, source: str, **kwargs) -> Optional[BaseCrawler]:
        """创建爬虫实例"""
        crawler_class = cls.get(source)
        if crawler_class:
            return crawler_class(**kwargs)
        return None


# 装饰器方式注册
def register_crawler(crawler_class: type) -> type:
    """爬虫注册装饰器"""
    return CrawlerRegistry.register(crawler_class)
