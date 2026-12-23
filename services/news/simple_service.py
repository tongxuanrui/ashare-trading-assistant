"""
新闻服务适配器

简化版服务，适配 run_news_service.py 的调用方式
"""

import logging
from dataclasses import dataclass
from typing import Dict, List

logger = logging.getLogger(__name__)


@dataclass
class CrawlResult:
    """爬取结果"""
    news_count: int
    errors: List[str]


class SimpleNewsService:
    """
    简化版新闻服务
    
    适配 run_news_service.py 的调用方式
    """
    
    def __init__(self):
        try:
            from services.news.crawlers.multi_source_crawler import MultiSourceCrawler
        except ModuleNotFoundError as exc:
            if exc.name not in {"services.news.crawlers", "services.news.crawlers.multi_source_crawler"}:
                raise
            raise RuntimeError(
                "旧多源新闻服务所需的 services.news.crawlers 未随公开版提供，详见 docs/EXTENSIONS.md"
            ) from exc
        self.logger = logging.getLogger(__name__)
        self._crawler_type = MultiSourceCrawler
    
    def crawl_all(self, use_mock: bool = False) -> Dict[str, CrawlResult]:
        """
        爬取所有来源
        
        Args:
            use_mock: 是否使用模拟数据
            
        Returns:
            Dict[str, CrawlResult]: 各来源爬取结果
        """
        results = {}
        
        if use_mock:
            # 使用模拟数据
            return self._mock_crawl()
        
        # 使用多源爬虫
        from core.database import save_news_batch

        multi_crawler = self._crawler_type(
            use_cache=False,
            dedup=True,
            max_per_source=20
        )
        
        try:
            self.logger.info("开始多源爬取...")
            all_news = multi_crawler.fetch_all()
            
            # 保存到数据库
            if all_news:
                news_list = []
                for news in all_news:
                    news_list.append({
                        'source': news.source,
                        'source_id': news.id,
                        'title': news.title,
                        'content': news.content,
                        'url': news.url,
                        'publish_time': news.created_at,
                        'impact_score': getattr(news, 'impact_score', 50),
                        'sentiment': 'neutral',
                        'related_stocks': ','.join(getattr(news, 'extra_data', {}).get('codes', [])),
                        'keywords': ','.join(news.tags) if news.tags else ''
                    })
                
                save_news_batch(news_list)
                self.logger.info(f"保存 {len(news_list)} 条新闻到数据库")
            
            results['multi_source'] = CrawlResult(
                news_count=len(all_news),
                errors=[]
            )
            
        except Exception as e:
            self.logger.error(f"多源爬取失败: {e}")
            results['multi_source'] = CrawlResult(
                news_count=0,
                errors=[str(e)]
            )
        
        return results
    
    def _mock_crawl(self) -> Dict[str, CrawlResult]:
        """模拟爬取（用于测试）"""
        mock_data = [
            {
                'source': 'cls',
                'source_id': 'mock_001',
                'title': 'AI算力需求持续增长',
                'content': '随着大模型应用落地，AI算力需求持续爆发...',
                'url': 'https://example.com/1',
                'publish_time': '2026-01-01T09:00:00',
                'impact_score': 85,
                'sentiment': 'positive',
                'related_stocks': '002261,603019',
                'keywords': 'AI,算力,大模型'
            },
            {
                'source': 'wscn',
                'source_id': 'mock_002',
                'title': '美联储暗示可能降息',
                'content': '美联储主席在最新讲话中表示...',
                'url': 'https://example.com/2',
                'publish_time': '2026-01-01T09:05:00',
                'impact_score': 90,
                'sentiment': 'positive',
                'related_stocks': '',
                'keywords': '美联储,降息,宏观'
            }
        ]
        
        return {
            'mock': CrawlResult(news_count=len(mock_data), errors=[])
        }


# 导出兼容名称
NewsCrawlerService = SimpleNewsService
