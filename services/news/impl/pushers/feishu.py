"""
新闻推送服务

将高影响力新闻推送到消息队列，由Agent消费
"""

import logging
from typing import List, Callable, Optional

from services.news.interfaces import IPusher
from services.news.models import News

# 导入消息队列
import sys
sys.path.insert(0, '.')
from core.message_queue import enqueue_news


logger = logging.getLogger("news.pusher")


class FeishuPusher(IPusher):
    """
    飞书推送实现
    
    将新闻推送到飞书机器人
    """
    
    def __init__(self, min_impact: int = 70):
        """
        Args:
            min_impact: 最小影响力分数才推送
        """
        self.min_impact = min_impact
        self.logger = logging.getLogger("news.feishu_pusher")
    
    def push(self, news: News) -> bool:
        """推送单条新闻到消息队列"""
        if news.impact_score < self.min_impact:
            return False
        
        try:
            message = self._format_message(news)
            # 存入消息队列，由Agent消费
            msg_id = enqueue_news(
                title=news.title,
                content=message,
                source=news.source,
                impact_score=news.impact_score,
                related_stocks=news.related_stocks
            )
            self.logger.info(f"新闻已入队 [#{msg_id}]: {news.title[:30]}...")
            return True
        except Exception as e:
            self.logger.error(f"入队失败: {e}")
            return False
    
    def push_batch(self, news_list: List[News]) -> int:
        """批量推送到消息队列"""
        count = 0
        for news in news_list:
            if self.push(news):
                count += 1
        self.logger.info(f"批量入队完成: {count}/{len(news_list)} 条")
        return count
    
    def _format_message(self, news: News) -> str:
        """格式化新闻消息"""
        # 影响力等级
        if news.impact_score >= 80:
            level = "🚨 重大"
        elif news.impact_score >= 70:
            level = "⚠️ 重要"
        else:
            level = "📰 一般"
        
        # 情感符号
        sentiment_icon = {
            'positive': '📈',
            'negative': '📉',
            'neutral': '➖'
        }.get(news.sentiment.value, '➖')
        
        # 关联股票
        stocks = f" | 股票: {','.join(news.stock_codes)}" if news.stock_codes else ""
        
        # 格式化时间
        time_str = news.publish_time.strftime("%H:%M") if news.publish_time else ""
        
        message = f"""{level} 财经快讯 {time_str}
━━━━━━━━━━━━━━━━━━━━━
{sentiment_icon} {news.title}

{news.content[:100]}{'...' if len(news.content) > 100 else ''}{stocks}
━━━━━━━━━━━━━━━━━━━━━
来源: {news.source} | 影响力: {news.impact_score}/100
"""
        return message


class ConsolePusher(IPusher):
    """控制台推送（测试用）"""
    
    def __init__(self, min_impact: int = 0):
        self.min_impact = min_impact
    
    def push(self, news: News) -> bool:
        if news.impact_score < self.min_impact:
            return False
        
        print(f"\n{'='*50}")
        print(f"[{news.impact_score}分] {news.title}")
        print(f"{'='*50}")
        print(f"{news.content[:200]}...")
        print(f"来源: {news.source} | 股票: {news.stock_codes}")
        return True
    
    def push_batch(self, news_list: List[News]) -> int:
        count = 0
        for news in news_list:
            if self.push(news):
                count += 1
        return count
