"""
抽象接口定义

面向接口编程，不依赖具体实现
"""

from abc import ABC, abstractmethod
from typing import List, Optional

from services.news.models import RawData, News, FetchMetrics
from services.news.exceptions import NewsException


class ISource(ABC):
    """
    数据源接口
    
    职责：获取原始数据，不做任何处理
    """
    
    name: str = ""      # 显示名称
    source: str = ""    # 唯一标识
    
    @abstractmethod
    def fetch_raw(self, **kwargs) -> List[RawData]:
        """
        获取原始数据
        
        Returns:
            List[RawData]: 原始数据列表（可能包含错误标记）
        """
        pass
    
    def fetch_raw_with_retry(self, **kwargs) -> List[RawData]:
        """
        带重试的获取（默认实现，可覆盖）
        """
        return self.fetch_raw(**kwargs)
    
    def health_check(self) -> bool:
        """
        健康检查
        
        Returns:
            bool: 数据源是否可用
        """
        return True


class ICleaner(ABC):
    """
    数据清洗接口
    
    职责：将原始数据转换为标准格式
    """
    
    source: str = ""    # 对应的数据源标识
    
    @abstractmethod
    def clean(self, raw_data_list: List[RawData]) -> List[News]:
        """
        清洗原始数据
        
        Args:
            raw_data_list: 原始数据列表
            
        Returns:
            List[News]: 标准化新闻列表
        """
        pass
    
    def clean_single(self, raw_data: RawData) -> Optional[News]:
        """清洗单条数据（默认实现）"""
        if raw_data.error:
            return None
        try:
            return self._parse_raw(raw_data)
        except Exception as e:
            return None
    
    @abstractmethod
    def _parse_raw(self, raw_data: RawData) -> Optional[News]:
        """解析单条原始数据 - 子类实现"""
        pass


class IFilter(ABC):
    """
    过滤器接口
    
    职责：根据业务规则过滤新闻
    """
    
    @abstractmethod
    def filter(self, news_list: List[News]) -> List[News]:
        """
        过滤新闻
        
        Args:
            news_list: 待过滤的新闻列表
            
        Returns:
            List[News]: 过滤后的新闻列表
        """
        pass
    
    def should_push(self, news: News) -> bool:
        """
        判断单条新闻是否应该推送
        
        Args:
            news: 单条新闻
            
        Returns:
            bool: 是否应该推送
        """
        return True


class IPusher(ABC):
    """
    推送器接口
    
    职责：将新闻推送到指定渠道
    """
    
    @abstractmethod
    def push(self, news: News) -> bool:
        """
        推送单条新闻
        
        Args:
            news: 要推送的新闻
            
        Returns:
            bool: 推送是否成功
        """
        pass
    
    @abstractmethod
    def push_batch(self, news_list: List[News]) -> int:
        """
        批量推送
        
        Args:
            news_list: 要推送的新闻列表
            
        Returns:
            int: 成功推送的数量
        """
        pass


class IRepository(ABC):
    """
    存储接口
    
    职责：持久化新闻数据
    """
    
    @abstractmethod
    def save(self, news: News) -> bool:
        """保存单条新闻"""
        pass
    
    @abstractmethod
    def save_batch(self, news_list: List[News]) -> int:
        """批量保存"""
        pass
    
    @abstractmethod
    def get_by_id(self, news_id: str) -> Optional[News]:
        """根据ID获取"""
        pass
    
    @abstractmethod
    def exists(self, news_id: str) -> bool:
        """检查是否存在"""
        pass
    
    @abstractmethod
    def get_recent(self, limit: int = 100, 
                   source: str = None) -> List[News]:
        """获取最近的新闻"""
        pass
    
    @abstractmethod
    def get_by_stock(self, stock_code: str, 
                     limit: int = 100) -> List[News]:
        """获取某股票的关联新闻"""
        pass


class ICrawler(ABC):
    """
    爬虫接口
    
    职责：组合 Source + Cleaner 完成数据抓取
    """
    
    name: str = ""
    source: str = ""
    
    @abstractmethod
    def fetch(self, **kwargs) -> List[News]:
        """抓取新闻"""
        pass
    
    @abstractmethod
    def get_metrics(self) -> Optional[FetchMetrics]:
        """获取上次抓取的指标"""
        pass
