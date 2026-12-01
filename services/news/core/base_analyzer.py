"""
分析器基类

所有新闻分析器的抽象基类
"""

from abc import ABC, abstractmethod
from typing import Optional
import logging

from services.news.models import News


class BaseAnalyzer(ABC):
    """新闻分析器基类"""
    
    def __init__(self):
        self.logger = logging.getLogger(self.__class__.__name__)
    
    @abstractmethod
    def analyze(self, news: News) -> None:
        """
        分析新闻
        
        Args:
            news: 新闻对象（会被修改）
        """
        pass
