"""
数据源基类

职责：只负责获取原始数据，不做任何业务处理
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import logging
import time
import requests

logger = logging.getLogger(__name__)


@dataclass
class RawData:
    """原始数据容器"""
    source: str                    # 来源标识
    raw: Dict[str, Any]           # 原始JSON/HTML
    fetched_at: float             # 获取时间戳
    url: str = ""                 # 请求URL
    status_code: int = 200        # HTTP状态
    error: Optional[str] = None   # 错误信息


class DataSource(ABC):
    """
    数据源基类
    
    子类必须实现：
    - fetch_raw() -> List[RawData]: 获取原始数据
    
    可选重写：
    - _request(): 自定义请求逻辑
    - _handle_error(): 错误处理
    """
    
    name: str = ""           # 数据源名称
    source: str = ""         # 来源标识
    
    # 请求配置
    timeout: int = 30
    max_retries: int = 3
    retry_delay: float = 2.0
    rate_limit: float = 1.0  # 最小请求间隔（秒）
    
    def __init__(self):
        self.logger = logging.getLogger(f"{__name__}.{self.source}")
        self.session = requests.Session()
        self._last_request_time: float = 0
        self._request_count: int = 0
    
    @abstractmethod
    def fetch_raw(self, **kwargs) -> List[RawData]:
        """
        获取原始数据 - 子类必须实现
        
        Returns:
            List[RawData]: 原始数据列表
        """
        pass
    
    def fetch_raw_with_retry(self, **kwargs) -> List[RawData]:
        """带重试的获取"""
        for attempt in range(self.max_retries):
            try:
                self._apply_rate_limit()
                results = self.fetch_raw(**kwargs)
                self._request_count += 1
                return results
                
            except Exception as e:
                self.logger.warning(f"[{self.source}] 第{attempt+1}次失败: {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(self.retry_delay * (attempt + 1))
                else:
                    self.logger.error(f"[{self.source}] 最终失败: {e}")
                    return []
    
    def _apply_rate_limit(self):
        """限流控制"""
        elapsed = time.time() - self._last_request_time
        if elapsed < self.rate_limit:
            time.sleep(self.rate_limit - elapsed)
        self._last_request_time = time.time()
    
    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """统一请求方法"""
        default_kwargs = {
            'timeout': self.timeout,
            'headers': self._get_headers(),
        }
        default_kwargs.update(kwargs)
        
        return self.session.request(method, url, **default_kwargs)
    
    def _get_headers(self) -> Dict[str, str]:
        """默认请求头"""
        return {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'zh-CN,zh;q=0.9',
        }
    
    def _create_raw(self, raw_data: dict, url: str = "", status_code: int = 200) -> RawData:
        """创建RawData对象"""
        return RawData(
            source=self.source,
            raw=raw_data,
            fetched_at=time.time(),
            url=url,
            status_code=status_code,
        )
    
    def _create_error(self, error_msg: str, url: str = "") -> RawData:
        """创建错误RawData"""
        return RawData(
            source=self.source,
            raw={},
            fetched_at=time.time(),
            url=url,
            status_code=0,
            error=error_msg,
        )


class DataSourceRegistry:
    """数据源注册表"""
    
    _sources: Dict[str, type] = {}
    
    @classmethod
    def register(cls, source_class: type):
        """注册数据源"""
        if not issubclass(source_class, DataSource):
            raise ValueError(f"{source_class} 必须继承 DataSource")
        cls._sources[source_class.source] = source_class
        logger.info(f"注册数据源: {source_class.source}")
        return source_class
    
    @classmethod
    def get(cls, source: str) -> Optional[type]:
        """获取数据源类"""
        return cls._sources.get(source)
    
    @classmethod
    def get_all(cls) -> Dict[str, type]:
        """获取所有数据源"""
        return cls._sources.copy()
    
    @classmethod
    def create(cls, source: str, **kwargs) -> Optional[DataSource]:
        """创建数据源实例"""
        source_class = cls.get(source)
        if source_class:
            return source_class(**kwargs)
        return None


def register_source(source_class: type) -> type:
    """数据源注册装饰器"""
    return DataSourceRegistry.register(source_class)
