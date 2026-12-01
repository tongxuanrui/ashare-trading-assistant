"""
内存存储实现
"""

from typing import List, Optional
from collections import deque

from services.news.interfaces import IRepository
from services.news.models import News
from services.news.registry import register_repository


@register_repository("memory")
class MemoryRepository(IRepository):
    """
    内存存储
    
    适合：
    - 测试
    - 短期缓存
    - 数据量小的场景
    
    限制：
    - 进程重启数据丢失
    - 内存有限
    """
    
    def __init__(self, max_size: int = 10000):
        self._storage: dict = {}  # id -> News
        self._order: deque = deque(maxlen=max_size)  # 按时间排序的id
    
    def save(self, news: News) -> bool:
        """保存单条新闻"""
        self._storage[news.id] = news
        if news.id not in self._order:
            self._order.append(news.id)
        return True
    
    def save_batch(self, news_list: List[News]) -> int:
        """批量保存"""
        count = 0
        for news in news_list:
            if self.save(news):
                count += 1
        return count
    
    def get_by_id(self, news_id: str) -> Optional[News]:
        """根据ID获取"""
        return self._storage.get(news_id)
    
    def exists(self, news_id: str) -> bool:
        """检查是否存在"""
        return news_id in self._storage
    
    def get_recent(self, limit: int = 100, 
                   source: str = None) -> List[News]:
        """获取最近的新闻"""
        results = []
        for id in reversed(self._order):
            news = self._storage.get(id)
            if news:
                if source is None or news.source == source:
                    results.append(news)
                    if len(results) >= limit:
                        break
        return results
    
    def get_by_stock(self, stock_code: str, 
                     limit: int = 100) -> List[News]:
        """获取某股票的关联新闻"""
        results = []
        for id in reversed(self._order):
            news = self._storage.get(id)
            if news and stock_code in news.stock_codes:
                results.append(news)
                if len(results) >= limit:
                    break
        return results
    
    def clear(self):
        """清空存储"""
        self._storage.clear()
        self._order.clear()
    
    def __len__(self) -> int:
        return len(self._storage)
