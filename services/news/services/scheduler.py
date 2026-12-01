"""
调度器服务

定时调度爬虫运行
"""

import logging
import threading
import time
from typing import Optional, Callable, List
from datetime import datetime

from services.news.services.crawler import CrawlerService
from services.news.models import News
from services.news.config import get_config


class SchedulerService:
    """
    调度器服务
    
    职责：
    - 定时触发爬虫
    - 错误恢复
    - 优雅停止
    """
    
    def __init__(self, 
                 crawler_service: CrawlerService = None,
                 interval: int = None):
        """
        Args:
            crawler_service: 爬虫服务实例
            interval: 抓取间隔（秒），默认从配置读取
        """
        self.logger = logging.getLogger("news.scheduler")
        
        self.crawler = crawler_service or CrawlerService()
        self.config = get_config().scheduler
        self.interval = interval or self.config.interval
        
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        
        # 回调
        self.on_tick: Optional[Callable[[List[News]], None]] = None
        self.on_error: Optional[Callable[[Exception], None]] = None
    
    def start(self, blocking: bool = False):
        """
        启动调度器
        
        Args:
            blocking: 是否阻塞当前线程
        """
        if self._running:
            self.logger.warning("调度器已在运行")
            return
        
        self._running = True
        self._stop_event.clear()
        
        if blocking:
            self._run_loop()
        else:
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
        
        self.logger.info(f"调度器启动，间隔: {self.interval}s")
    
    def stop(self, timeout: float = 10.0):
        """
        停止调度器
        
        Args:
            timeout: 等待超时时间
        """
        if not self._running:
            return
        
        self._running = False
        self._stop_event.set()
        
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        
        self.logger.info("调度器已停止")
    
    def _run_loop(self):
        """主循环"""
        while self._running:
            try:
                self._tick()
            except Exception as e:
                self.logger.error(f"调度异常: {e}")
                if self.on_error:
                    self.on_error(e)
                
                # 错误后等待较短时间再试
                time.sleep(self.config.error_retry_interval)
                continue
            
            # 等待下一次调度
            if self._stop_event.wait(self.interval):
                break
    
    def _tick(self):
        """执行一次抓取"""
        self.logger.debug(f"开始抓取: {datetime.now()}")
        
        news_list = self.crawler.fetch_and_filter(
            limit=self.config.max_items_per_run
        )
        
        if self.on_tick:
            self.on_tick(news_list)
        
        self.logger.debug(f"抓取完成: {len(news_list)} 条")
    
    def run_once(self) -> List[News]:
        """执行一次抓取（不启动循环）"""
        return self.crawler.fetch_and_filter()
    
    def is_running(self) -> bool:
        """检查是否正在运行"""
        return self._running


# 便捷函数
def create_default_scheduler() -> SchedulerService:
    """创建默认调度器"""
    return SchedulerService()


def start_news_scheduler(interval: int = 300, 
                        on_news: Callable[[List[News]], None] = None) -> SchedulerService:
    """
    快速启动新闻调度器
    
    Args:
        interval: 抓取间隔（秒）
        on_news: 新闻回调函数
        
    Returns:
        SchedulerService实例
    """
    scheduler = SchedulerService(interval=interval)
    
    if on_news:
        scheduler.on_tick = on_news
    
    scheduler.start(blocking=False)
    return scheduler
