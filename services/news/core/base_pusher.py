"""
推送器基类

所有新闻推送器的抽象基类
"""

from abc import ABC, abstractmethod
import logging

from services.news.models import News


class BasePusher(ABC):
    """新闻推送器基类"""
    
    def __init__(self):
        self.logger = logging.getLogger(self.__class__.__name__)
    
    @abstractmethod
    def push(self, news: News) -> bool:
        """
        推送新闻
        
        Args:
            news: 新闻对象
            
        Returns:
            bool: 推送是否成功
        """
        pass
