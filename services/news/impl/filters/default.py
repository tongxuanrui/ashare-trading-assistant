"""
默认过滤器
"""

from typing import List, Set
from datetime import datetime, timedelta

from services.news.interfaces import IFilter
from services.news.models import News
from services.news.config import get_config
from services.news.registry import register_filter


@register_filter("default")
class DefaultNewsFilter(IFilter):
    """
    默认新闻过滤器
    
    过滤规则：
    1. 影响力 >= 阈值
    2. 涉及监控股票或关注标签
    3. 去重（时间窗口内）
    """
    
    def __init__(self):
        self.config = get_config().filter
        self._seen_ids: Set[str] = set()
        self._seen_times: dict = {}  # id -> 首次看到时间
    
    def filter(self, news_list: List[News]) -> List[News]:
        """过滤新闻列表"""
        results = []
        now = datetime.now()
        
        # 清理过期记录
        self._cleanup_seen(now)
        
        for news in news_list:
            if self.should_push(news):
                results.append(news)
                self._seen_ids.add(news.id)
                if news.id not in self._seen_times:
                    self._seen_times[news.id] = now
        
        return results
    
    def should_push(self, news: News) -> bool:
        """判断是否应该推送"""
        # 1. 影响力检查
        if news.impact_score < self.config.min_impact_score:
            return False
        
        # 2. 去重检查
        if news.id in self._seen_ids:
            return False
        
        # 3. 股票关联检查
        if self.config.watch_stock_codes:
            if not any(code in self.config.watch_stock_codes 
                      for code in news.stock_codes):
                # 没有关联股票，检查标签
                if not any(tag in self.config.watch_tags for tag in news.tags):
                    return False
        
        return True
    
    def _cleanup_seen(self, now: datetime):
        """清理过期的去重记录"""
        window = timedelta(minutes=self.config.dedup_window_minutes)
        expired = [
            id for id, time in self._seen_times.items()
            if now - time > window
        ]
        for id in expired:
            self._seen_ids.discard(id)
            del self._seen_times[id]
    
    def get_push_message(self, news_list: List[News]) -> str:
        """生成推送消息"""
        if not news_list:
            return ""
        
        lines = [f"📰 发现 {len(news_list)} 条重要新闻", "=" * 40]
        
        for i, news in enumerate(news_list[:5], 1):
            lines.append(f"\n[{i}] {news.title}")
            if news.stock_codes:
                lines.append(f"    股票: {', '.join(news.stock_codes[:3])}")
            lines.append(f"    标签: {', '.join(news.tags[:3])}")
            lines.append(f"    影响力: {news.impact_score}/100")
        
        if len(news_list) > 5:
            lines.append(f"\n... 还有 {len(news_list) - 5} 条")
        
        return "\n".join(lines)
