"""
爬虫基类

组合 Source + Cleaner，实现 ICrawler 接口
"""

from typing import List, Optional, Type
from datetime import datetime

from services.news.interfaces import ICrawler, ISource, ICleaner
from services.news.models import News, FetchMetrics
from services.news.registry import create_source, create_cleaner


class BaseCrawler(ICrawler):
    """
    爬虫抽象基类
    
    通过 source_class 和 cleaner_class 自动创建组件
    """
    
    name: str = ""
    source: str = ""
    source_class: Type[ISource] = None
    cleaner_class: Type[ICleaner] = None
    
    def __init__(self):
        self._source: ISource = None
        self._cleaner: ICleaner = None
        self._last_metrics: Optional[FetchMetrics] = None
    
    @property
    def source_instance(self) -> ISource:
        """懒加载Source"""
        if self._source is None:
            if self.source_class:
                self._source = self.source_class()
            else:
                self._source = create_source(self.source)
        return self._source
    
    @property
    def cleaner_instance(self) -> ICleaner:
        """懒加载Cleaner"""
        if self._cleaner is None:
            if self.cleaner_class:
                self._cleaner = self.cleaner_class()
            else:
                self._cleaner = create_cleaner(self.source)
        return self._cleaner
    
    def fetch(self, **kwargs) -> List[News]:
        """
        抓取新闻
        
        流程：
        1. Source.fetch_raw() 获取原始数据
        2. Cleaner.clean() 清洗为标准格式
        3. 记录指标
        """
        start_time = datetime.now()
        
        try:
            # 1. 获取原始数据
            raw_list = self.source_instance.fetch_raw_with_retry(**kwargs)
            
            # 2. 清洗数据
            results = self.cleaner_instance.clean(raw_list)
            
            # 3. 记录指标
            self._last_metrics = FetchMetrics(
                source=self.source,
                start_time=start_time,
                end_time=datetime.now(),
                raw_count=len(raw_list),
                success_count=len(results),
                error_count=len(raw_list) - len([r for r in raw_list if not r.error]) - len(results),
            )
            
            return results
            
        except Exception as e:
            # 记录失败指标
            self._last_metrics = FetchMetrics(
                source=self.source,
                start_time=start_time,
                end_time=datetime.now(),
                error_count=1,
                error_message=str(e)
            )
            raise
    
    def get_metrics(self) -> Optional[FetchMetrics]:
        """获取上次抓取的指标"""
        return self._last_metrics
