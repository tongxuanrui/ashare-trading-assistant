"""
数据库存储实现

将新闻存储到SQLite数据库
"""

import logging
from typing import List

from services.news.interfaces import IRepository
from services.news.models import News

# 导入数据库模块
import sys
sys.path.insert(0, '.')
from core.database import save_news_batch, get_recent_news


logger = logging.getLogger("news.db_repository")


class DatabaseRepository(IRepository):
    """
    数据库存储实现
    
    使用openclaw.db存储新闻
    """
    
    def __init__(self):
        self.logger = logging.getLogger("news.db_repository")
    
    def save(self, news: News) -> bool:
        """保存单条新闻"""
        try:
            save_news_batch([news.to_dict()])
            return True
        except Exception as e:
            self.logger.error(f"保存新闻失败: {e}")
            return False
    
    def save_batch(self, news_list: List[News]) -> int:
        """批量保存新闻"""
        if not news_list:
            return 0
        
        try:
            data = [news.to_dict() for news in news_list]
            save_news_batch(data)
            self.logger.info(f"批量保存 {len(news_list)} 条新闻")
            return len(news_list)
            
        except Exception as e:
            self.logger.error(f"批量保存失败: {e}")
            return 0
    
    def get_recent(self, limit: int = 50) -> List[News]:
        """获取最近新闻"""
        rows = get_recent_news(limit=limit)
        return [self._row_to_news(r) for r in rows]
    
    def get_by_id(self, news_id: str) -> News:
        """根据ID获取新闻"""
        # 简化实现，实际应该添加按ID查询
        return None
    
    def exists(self, news_id: str) -> bool:
        """检查新闻是否已存在"""
        # 使用INSERT OR IGNORE处理重复
        return False
    
    def _row_to_news(self, row: dict) -> News:
        """将数据库行转换为News对象"""
        from services.news.models import Sentiment
        
        return News(
            id=row.get('id', ''),
            source=row.get('source', ''),
            title=row.get('title', ''),
            content=row.get('content', ''),
            url=row.get('url', ''),
            stock_codes=row.get('stock_codes', '').split(',') if row.get('stock_codes') else [],
            tags=row.get('tags', '').split(',') if row.get('tags') else [],
            sentiment=Sentiment(row.get('sentiment', 'neutral')),
            impact_score=row.get('impact_score', 50),
        )
