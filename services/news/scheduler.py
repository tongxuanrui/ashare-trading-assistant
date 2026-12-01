#!/usr/bin/env python3
"""
新闻定时任务

每5分钟抓取一次财联社新闻，推送高影响力内容
支持多群推送
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import time
import logging
from datetime import datetime
from typing import List

from services.news import CrawlerService
from services.news.impl.pushers.feishu import FeishuPusher, ConsolePusher
from services.news.stock_matcher import get_matcher
from services.news.push_config import get_push_targets, format_group_message, PushTargetType

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("news.scheduler")


class NewsScheduler:
    """新闻定时调度器"""
    
    def __init__(self, interval: int = 300, test_mode: bool = False):
        """
        Args:
            interval: 抓取间隔（秒），默认5分钟
            test_mode: 测试模式（只打印不推送）
        """
        self.interval = interval
        self.test_mode = test_mode
        self.crawler = CrawlerService(crawler_sources=['cls'])
        self.pusher = ConsolePusher(min_impact=0) if test_mode else FeishuPusher(min_impact=70)
        self.matcher = get_matcher()
        self.last_check_time = None
        self.pushed_news_ids = set()  # 已推送新闻ID，避免重复
        
    def run_once(self):
        """运行一次抓取"""
        logger.info("=" * 60)
        logger.info(f"开始抓取新闻 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        logger.info("=" * 60)
        
        try:
            # 1. 抓取新闻
            news_list = self.crawler.fetch_and_filter(limit=20)
            logger.info(f"抓取到 {len(news_list)} 条新闻")
            
            if not news_list:
                return
            
            # 2. 关联股票池
            for news in news_list:
                matched = self.matcher.match_news(news)
                if matched:
                    news.stock_codes = matched
                    logger.info(f"关联股票: {news.title[:30]}... -> {matched}")
            
            # 3. 筛选需要推送的新闻
            # - 影响力 >= 70
            # - 或关联股票池的新闻
            push_list = []
            for news in news_list:
                if news.impact_score >= 70:
                    push_list.append(news)
                elif self.matcher.is_related(news) and news.impact_score >= 50:
                    # 股票池相关新闻，降低门槛
                    push_list.append(news)
                    logger.info(f"股票池相关: {news.title[:30]}...")
            
            # 4. 推送到多个目标
            if push_list:
                logger.info(f"准备推送 {len(push_list)} 条新闻")
                self._push_to_targets(push_list)
            else:
                logger.info("无需要推送的新闻")
                
        except Exception as e:
            logger.error(f"抓取失败: {e}", exc_info=True)
    
    def _push_to_targets(self, news_list: List):
        """推送到多个目标（私聊+群聊）"""
        for news in news_list:
            # 检查是否已推送
            if news.id in self.pushed_news_ids:
                logger.debug(f"新闻已推送过，跳过: {news.title[:30]}")
                continue
            
            # 获取符合条件的推送目标
            has_stock = bool(news.stock_codes)
            targets = get_push_targets(news.impact_score, has_stock)
            
            if not targets:
                logger.debug(f"没有符合条件的推送目标: {news.title[:30]}")
                continue
            
            logger.info(f"新闻 '{news.title[:30]}...' 将推送到 {len(targets)} 个目标")
            
            # 推送到各个目标
            for target in targets:
                try:
                    if target.target_type == PushTargetType.GROUP:
                        # 群聊推送 - 使用简化格式
                        message = format_group_message({
                            'title': news.title,
                            'summary': news.content,
                            'source': news.source,
                            'impact_score': news.impact_score,
                            'time': news.publish_time.strftime("%H:%M") if news.publish_time else "",
                            'related_stocks': list(news.stock_codes) if news.stock_codes else []
                        })
                        self._send_to_group(target.target_id, message, target.name)
                    else:
                        # 私聊推送 - 使用原有 pusher
                        if self.pusher.push(news):
                            logger.info(f"已推送到私聊: {target.name}")
                except Exception as e:
                    logger.error(f"推送到 {target.name} 失败: {e}")
            
            # 标记为已推送
            self.pushed_news_ids.add(news.id)
    
    def _send_to_group(self, group_id: str, message: str, group_name: str):
        """发送消息到飞书群聊"""
        if self.test_mode:
            logger.info(f"[测试模式] 将发送到群 '{group_name}':\n{message[:100]}...")
            return
        
        try:
            # 使用 sessions_send 发送消息到群聊
            from tools import sessions_send
            
            # 构建群聊会话 key
            # 格式: agent:main:feishu:group:<group_id>
            session_key = f"agent:main:feishu:group:{group_id}"
            
            sessions_send(sessionKey=session_key, message=message)
            logger.info(f"成功发送到群 '{group_name}'")
            
        except Exception as e:
            logger.error(f"发送到群 '{group_name}' 失败: {e}")
    
    def run_forever(self):
        """持续运行"""
        logger.info(f"新闻调度器启动，间隔: {self.interval}秒")
        
        while True:
            self.run_once()
            logger.info(f"等待 {self.interval} 秒后下次抓取...")
            time.sleep(self.interval)


def main():
    """主函数"""
    import argparse
    
    parser = argparse.ArgumentParser(description='新闻定时抓取')
    parser.add_argument('--once', action='store_true', help='只运行一次')
    parser.add_argument('--interval', type=int, default=300, help='抓取间隔(秒)')
    parser.add_argument('--test', action='store_true', help='测试模式（只打印不推送）')
    args = parser.parse_args()
    
    scheduler = NewsScheduler(interval=args.interval, test_mode=args.test)
    
    if args.once:
        scheduler.run_once()
    else:
        scheduler.run_forever()


if __name__ == '__main__':
    main()
