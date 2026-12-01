"""
新闻爬虫服务

整合爬虫、清洗、分析、推送的完整流程
"""

import logging
from typing import List, Optional
from datetime import datetime

from services.news.models import News
from services.news.core.base_crawler import BaseCrawler
from services.news.core.base_cleaner import BaseCleaner
from services.news.core.base_analyzer import BaseAnalyzer
from services.news.core.base_pusher import BasePusher

logger = logging.getLogger(__name__)


class NewsCrawlerService:
    """新闻爬虫服务"""
    
    def __init__(
        self,
        crawler: BaseCrawler,
        cleaner: BaseCleaner,
        analyzer: BaseAnalyzer,
        pushers: List[BasePusher]
    ):
        """
        初始化服务
        
        Args:
            crawler: 爬虫实例
            cleaner: 清洗器实例
            analyzer: 分析器实例
            pushers: 推送器列表
        """
        self.crawler = crawler
        self.cleaner = cleaner
        self.analyzer = analyzer
        self.pushers = pushers
        self.logger = logging.getLogger(__name__)
    
    def run_once(self, test_mode: bool = False) -> dict:
        """
        运行一次完整流程
        
        Args:
            test_mode: 测试模式（只打印不推送）
            
        Returns:
            dict: 运行结果统计
        """
        stats = {
            'crawled': 0,
            'cleaned': 0,
            'analyzed': 0,
            'pushed': 0,
            'errors': []
        }
        
        try:
            # 1. 抓取数据
            self.logger.info("开始抓取新闻...")
            raw_data = self.crawler.fetch()
            stats['crawled'] = len(raw_data)
            self.logger.info(f"抓取完成: {len(raw_data)} 条")
            
            if not raw_data:
                return stats
            
            # 2. 清洗数据
            self.logger.info("开始清洗数据...")
            news_list = self.cleaner.clean(raw_data)
            stats['cleaned'] = len(news_list)
            self.logger.info(f"清洗完成: {len(news_list)} 条")
            
            if not news_list:
                return stats
            
            # 3. 分析数据
            self.logger.info("开始分析数据...")
            for news in news_list:
                try:
                    self.analyzer.analyze(news)
                    stats['analyzed'] += 1
                except Exception as e:
                    self.logger.warning(f"分析失败: {e}")
            
            self.logger.info(f"分析完成: {stats['analyzed']} 条")
            
            # 4. 推送数据
            if test_mode:
                self.logger.info("测试模式: 跳过推送")
                for news in news_list:
                    self.logger.info(f"[测试] {news.title} (影响力: {news.impact_score})")
            else:
                self.logger.info("开始推送...")
                for news in news_list:
                    for pusher in self.pushers:
                        try:
                            if pusher.push(news):
                                stats['pushed'] += 1
                                break  # 一个推送成功就停止
                        except Exception as e:
                            self.logger.warning(f"推送失败: {e}")
                
                self.logger.info(f"推送完成: {stats['pushed']} 条")
            
            return stats
            
        except Exception as e:
            self.logger.error(f"运行失败: {e}")
            stats['errors'].append(str(e))
            return stats
