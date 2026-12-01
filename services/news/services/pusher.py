"""
推送服务

封装飞书推送逻辑
"""

import logging
from typing import List, Callable

from services.news.models import News


class PushService:
    """
    推送服务
    
    职责：
    - 格式化推送消息
    - 发送推送
    - 失败重试
    """
    
    def __init__(self, push_func: Callable[[str], bool] = None):
        """
        Args:
            push_func: 推送函数，接收消息文本返回是否成功
        """
        self.logger = logging.getLogger("news.push")
        self.push_func = push_func
    
    def push_news(self, news: News) -> bool:
        """推送单条新闻"""
        message = self._format_single(news)
        return self._do_push(message)
    
    def push_batch(self, news_list: List[News]) -> bool:
        """批量推送"""
        if not news_list:
            return True
        
        message = self._format_batch(news_list)
        return self._do_push(message)
    
    def _format_single(self, news: News) -> str:
        """格式化单条新闻"""
        lines = [
            f"📰 {news.title}",
            f"来源: {news.source}",
        ]
        
        if news.stock_codes:
            lines.append(f"股票: {', '.join(news.stock_codes)}")
        
        if news.tags:
            lines.append(f"标签: {', '.join(news.tags)}")
        
        lines.append(f"影响力: {news.impact_score}/100")
        
        if news.url:
            lines.append(f"链接: {news.url}")
        
        return "\n".join(lines)
    
    def _format_batch(self, news_list: List[News]) -> str:
        """格式化批量新闻"""
        lines = [
            f"📰 发现 {len(news_list)} 条重要新闻",
            "=" * 40,
        ]
        
        for i, news in enumerate(news_list[:5], 1):
            lines.append(f"\n[{i}] {news.title}")
            if news.stock_codes:
                lines.append(f"    股票: {', '.join(news.stock_codes[:3])}")
            lines.append(f"    标签: {', '.join(news.tags[:3])}")
            lines.append(f"    影响力: {news.impact_score}/100")
        
        if len(news_list) > 5:
            lines.append(f"\n... 还有 {len(news_list) - 5} 条")
        
        return "\n".join(lines)
    
    def _do_push(self, message: str) -> bool:
        """执行推送"""
        if not self.push_func:
            self.logger.warning("未配置推送函数")
            return False
        
        try:
            result = self.push_func(message)
            if result:
                self.logger.debug("推送成功")
            else:
                self.logger.warning("推送失败")
            return result
            
        except Exception as e:
            self.logger.error(f"推送异常: {e}")
            return False


# 便捷函数
def create_feishu_pusher(send_message_func) -> PushService:
    """
    创建飞书推送服务
    
    Args:
        send_message_func: 飞书发送函数
        
    Returns:
        PushService实例
    """
    return PushService(push_func=send_message_func)
