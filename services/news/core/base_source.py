"""
数据源基类

实现 ISource 接口，提供通用功能
"""

import time
import logging
import requests
from typing import List, Optional, Dict, Any
from datetime import datetime

from services.news.interfaces import ISource
from services.news.models import RawData
from services.news.config import get_config
from services.news.exceptions import FetchException
from services.news.metrics import get_metrics_collector


class BaseSource(ISource):
    """
    数据源抽象基类
    
    提供：
    - HTTP请求封装
    - 重试机制
    - 限流控制
    - 指标收集
    """
    
    name: str = ""
    source: str = ""
    
    def __init__(self):
        self.logger = logging.getLogger(f"news.source.{self.source}")
        self.config = get_config().source
        self.metrics = get_metrics_collector()
        
        self._session = requests.Session()
        self._session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.0'
        })
        self._last_request_time: float = 0
    
    def fetch_raw_with_retry(self, **kwargs) -> List[RawData]:
        """
        带重试的获取
        
        自动处理：
        - 限流
        - 重试
        - 指标收集
        """
        start_time = time.time()
        last_error = None
        
        for attempt in range(self.config.max_retries):
            try:
                self._apply_rate_limit()
                results = self.fetch_raw(**kwargs)
                
                # 记录成功
                duration_ms = int((time.time() - start_time) * 1000)
                self.metrics.record_request(self.source, True, duration_ms)
                
                return results
                
            except Exception as e:
                last_error = e
                self.logger.warning(f"第{attempt+1}次失败: {e}")
                
                if attempt < self.config.max_retries - 1:
                    time.sleep(self.config.retry_delay * (attempt + 1))
        
        # 记录失败
        duration_ms = int((time.time() - start_time) * 1000)
        error_msg = str(last_error) if last_error else "Unknown"
        self.metrics.record_request(self.source, False, duration_ms, error_msg)
        
        # 返回错误标记的RawData
        return [self._create_error(error_msg)]
    
    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """
        发送HTTP请求
        
        Args:
            method: HTTP方法
            url: URL
            **kwargs: 传递给requests的参数
            
        Returns:
            Response对象
        """
        timeout = kwargs.pop('timeout', self.config.timeout)
        
        try:
            response = self._session.request(
                method, url, 
                timeout=timeout,
                **kwargs
            )
            return response
            
        except requests.exceptions.Timeout:
            raise FetchException(
                f"请求超时 ({timeout}s)",
                source=self.source,
                url=url
            )
        except requests.exceptions.RequestException as e:
            raise FetchException(
                f"请求失败: {e}",
                source=self.source,
                url=url
            )
    
    def _apply_rate_limit(self):
        """限流控制"""
        min_interval = self.config.rate_limit
        elapsed = time.time() - self._last_request_time
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        self._last_request_time = time.time()
    
    def _create_raw(self, raw_data: Dict[str, Any], 
                    url: str = "", 
                    status_code: int = 200) -> RawData:
        """创建RawData对象"""
        return RawData(
            source=self.source,
            raw=raw_data,
            url=url,
            status_code=status_code,
            fetch_time=datetime.now()
        )
    
    def _create_error(self, error: str, url: str = "") -> RawData:
        """创建错误标记的RawData"""
        return RawData(
            source=self.source,
            raw={},
            url=url,
            status_code=0,
            fetch_time=datetime.now(),
            error=error
        )
