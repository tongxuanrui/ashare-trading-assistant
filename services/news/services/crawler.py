"""
爬虫服务

封装爬虫业务逻辑
"""

import logging
from typing import List, Callable, Optional
from datetime import datetime

from services.news.interfaces import ICrawler, IFilter, IRepository
from services.news.models import News, FetchMetrics
from services.news.registry import create_crawler, create_filter, create_repository
from services.news.metrics import get_metrics_collector


class CrawlerService:
    """
    爬虫服务
    
    职责：
    - 管理多个爬虫
    - 统一过滤
    - 持久化存储
    - 事件回调
    """
    
    def __init__(self, 
                 crawler_sources: List[str] = None,
                 filter_name: str = "default",
                 repository_name: str = "memory"):
        """
        Args:
            crawler_sources: 爬虫来源列表，如 ['cls', 'eastmoney']
            filter_name: 过滤器名称
            repository_name: 存储名称
        """
        self.logger = logging.getLogger("news.crawler_service")
        
        # 初始化组件
        self.crawlers: dict = {}
        self.filter: IFilter = create_filter(filter_name)
        self.repository: IRepository = create_repository(repository_name)
        self.metrics = get_metrics_collector()
        
        # 注册爬虫
        if crawler_sources:
            for source in crawler_sources:
                self.register_crawler(source)
        
        # 回调
        self.on_news_fetched: Optional[Callable[[List[News]], None]] = None
        self.on_news_filtered: Optional[Callable[[List[News]], None]] = None
    
    def register_crawler(self, source: str):
        """注册爬虫"""
        crawler = create_crawler(source)
        self.crawlers[source] = crawler
        self.logger.info(f"注册爬虫: {source}")
    
    def fetch_all(self, **kwargs) -> List[News]:
        """
        抓取所有爬虫的数据
        
        Returns:
            合并后的新闻列表（已去重）
        """
        all_news = []
        seen_ids = set()
        
        for source, crawler in self.crawlers.items():
            try:
                news_list = crawler.fetch(**kwargs)
                
                # 去重
                for news in news_list:
                    if news.id not in seen_ids:
                        all_news.append(news)
                        seen_ids.add(news.id)
                
                # 记录指标
                if metrics := crawler.get_metrics():
                    self.metrics.record_fetch_metrics(metrics)
                
                self.logger.info(f"[{source}] 抓取 {len(news_list)} 条")
                
            except Exception as e:
                self.logger.error(f"[{source}] 抓取失败: {e}")
        
        # 回调
        if self.on_news_fetched:
            self.on_news_fetched(all_news)
        
        return all_news
    
    def fetch_and_filter(self, **kwargs) -> List[News]:
        """
        抓取并过滤
        
        Returns:
            过滤后的新闻列表
        """
        # 1. 抓取
        all_news = self.fetch_all(**kwargs)
        
        # 2. 过滤
        filtered = self.filter.filter(all_news)
        
        # 3. 存储
        self.repository.save_batch(filtered)
        
        # 4. 回调
        if self.on_news_filtered:
            self.on_news_filtered(filtered)
        
        self.logger.info(f"过滤: {len(all_news)} -> {len(filtered)}")
        
        return filtered
    
    def get_metrics_summary(self) -> dict:
        """获取指标汇总"""
        return self.metrics.get_summary()
