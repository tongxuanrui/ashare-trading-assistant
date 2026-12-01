"""
新闻推送模块

整合爬虫、过滤、飞书推送
"""

import logging
from typing import List, Optional
from datetime import datetime

from core.news_crawler.cls_crawler import (
    CLSNewsCrawler, NewsItem, format_for_feishu
)
from core.news_crawler.news_filter import NewsFilter, should_push
from core.feishu_bot import send_text_message

logger = logging.getLogger(__name__)


class NewsPusher:
    """
    新闻推送器
    
    一站式新闻推送解决方案：
    1. 抓取财联社电报
    2. 根据持仓/监控池过滤
    3. 推送到飞书
    
    使用方式：
        pusher = NewsPusher()
        pusher.run_once()  # 单次推送
        # 或
        pusher.run_loop(interval=300)  # 循环运行
    """
    
    def __init__(
        self,
        min_importance: int = 30,
        max_push_per_run: int = 5
    ):
        """
        初始化推送器
        
        Args:
            min_importance: 最小重要性评分才推送
            max_push_per_run: 每次运行最多推送条数（防刷屏）
        """
        self.crawler = CLSNewsCrawler()
        self.filter = NewsFilter()
        self.min_importance = min_importance
        self.max_push_per_run = max_push_per_run
        
    def fetch_and_filter(self) -> List[NewsItem]:
        """
        获取并过滤新闻
        
        Returns:
            List[NewsItem]: 需要推送的新闻
        """
        logger.info("开始获取财联社新闻...")
        
        # 1. 获取最新新闻
        all_news = self.crawler.fetch_latest(limit=30)
        if not all_news:
            logger.warning("未获取到新闻")
            return []
        
        logger.info(f"获取到 {len(all_news)} 条新闻")
        
        # 2. 过滤已推送的
        new_news = self.crawler.filter_new(all_news)
        if not new_news:
            logger.info("没有新新闻")
            return []
        
        logger.info(f"其中 {len(new_news)} 条是新的")
        
        # 3. 根据持仓/监控池过滤
        filtered = self.filter.filter_news(new_news)
        if not filtered:
            logger.info("没有与用户相关的新闻")
            return []
        
        logger.info(f"其中 {len(filtered)} 条与用户相关")
        
        # 4. 按重要性筛选
        important = [n for n in filtered if should_push(n, self.min_importance)]
        
        # 限制数量
        if len(important) > self.max_push_per_run:
            logger.warning(f"重要新闻过多({len(important)})，只推送前{self.max_push_per_run}条")
            important = important[:self.max_push_per_run]
        
        return important
    
    def push_to_feishu(self, news_list: List[NewsItem]) -> bool:
        """
        推送到飞书
        
        Args:
            news_list: 新闻列表
            
        Returns:
            bool: 是否成功
        """
        if not news_list:
            return True
        
        success = True
        
        for news in news_list:
            try:
                msg = format_for_feishu(news)
                result = send_text_message(msg)
                
                if result:
                    logger.info(f"推送成功: {news.title[:30]}...")
                else:
                    logger.error(f"推送失败: {news.title[:30]}...")
                    success = False
                
                # 避免发送太快
                import time
                time.sleep(0.5)
                
            except Exception as e:
                logger.error(f"推送异常: {e}")
                success = False
        
        return success
    
    def run_once(self) -> int:
        """
        运行一次推送流程
        
        Returns:
            int: 推送的新闻数量
        """
        try:
            news_list = self.fetch_and_filter()
            
            if news_list:
                self.push_to_feishu(news_list)
                return len(news_list)
            else:
                return 0
                
        except Exception as e:
            logger.error(f"推送流程异常: {e}")
            return 0
    
    def run_loop(self, interval: int = 300):
        """
        循环运行（用于后台服务）
        
        Args:
            interval: 检查间隔（秒），默认5分钟
        """
        import time
        
        logger.info(f"新闻推送服务启动，检查间隔: {interval}秒")
        
        while True:
            try:
                count = self.run_once()
                if count > 0:
                    logger.info(f"本次推送 {count} 条新闻")
                
                time.sleep(interval)
                
            except KeyboardInterrupt:
                logger.info("服务停止")
                break
            except Exception as e:
                logger.error(f"循环异常: {e}")
                time.sleep(interval)


# 便捷函数
def push_news_once(min_importance: int = 30) -> int:
    """
    推送一次新闻（供外部调用）
    
    Args:
        min_importance: 最小重要性
        
    Returns:
        int: 推送数量
    """
    pusher = NewsPusher(min_importance=min_importance)
    return pusher.run_once()


def check_and_push() -> List[str]:
    """
    检查并推送新闻，返回推送的消息列表
    
    Returns:
        List[str]: 推送的消息内容（用于测试）
    """
    pusher = NewsPusher()
    news_list = pusher.fetch_and_filter()
    
    messages = []
    for news in news_list:
        msg = format_for_feishu(news)
        messages.append(msg)
        # 实际推送
        try:
            send_text_message(msg)
        except Exception as e:
            logger.error(f"推送失败: {e}")
    
    return messages


# 心跳任务集成
def news_heartbeat_task():
    """
    心跳任务：检查并推送新闻
    
    在HEARTBEAT.md中调用：
        from core.news_crawler.news_pusher import news_heartbeat_task
        news_heartbeat_task()
    """
    pusher = NewsPusher(min_importance=40)  # 心跳任务提高阈值，减少打扰
    count = pusher.run_once()
    
    if count > 0:
        logger.info(f"心跳任务推送 {count} 条新闻")
    
    return count


if __name__ == "__main__":
    # 测试
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    print("=" * 60)
    print("新闻推送模块测试")
    print("=" * 60)
    
    # 单次推送测试
    pusher = NewsPusher(min_importance=20)  # 测试时降低阈值
    count = pusher.run_once()
    
    print(f"\n测试完成，推送 {count} 条新闻")
