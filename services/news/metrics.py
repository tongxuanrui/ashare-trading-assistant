"""
指标收集

采集爬虫运行指标，用于监控和优化
"""

import time
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, field

from services.news.models import FetchMetrics


@dataclass
class SourceMetrics:
    """单个数据源的指标"""
    total_requests: int = 0
    success_requests: int = 0
    failed_requests: int = 0
    total_duration_ms: int = 0
    last_request_time: Optional[datetime] = None
    last_error: Optional[str] = None
    
    @property
    def avg_duration_ms(self) -> float:
        if self.total_requests == 0:
            return 0.0
        return self.total_duration_ms / self.total_requests
    
    @property
    def success_rate(self) -> float:
        if self.total_requests == 0:
            return 0.0
        return self.success_requests / self.total_requests


class MetricsCollector:
    """
    指标收集器
    
    单例模式，全局收集所有爬虫指标
    """
    
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance
    
    def _init(self):
        self._metrics: Dict[str, SourceMetrics] = defaultdict(SourceMetrics)
        self._history: List[FetchMetrics] = []
        self._max_history = 1000
    
    def record_request(self, source: str, success: bool, 
                       duration_ms: int, error: str = None):
        """记录请求"""
        m = self._metrics[source]
        m.total_requests += 1
        m.total_duration_ms += duration_ms
        m.last_request_time = datetime.now()
        
        if success:
            m.success_requests += 1
        else:
            m.failed_requests += 1
            m.last_error = error
    
    def record_fetch_metrics(self, metrics: FetchMetrics):
        """记录抓取指标"""
        self._history.append(metrics)
        
        # 限制历史记录大小
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]
    
    def get_source_metrics(self, source: str) -> SourceMetrics:
        """获取数据源指标"""
        return self._metrics[source]
    
    def get_all_metrics(self) -> Dict[str, SourceMetrics]:
        """获取所有指标"""
        return dict(self._metrics)
    
    def get_recent_history(self, source: str = None, 
                          limit: int = 100) -> List[FetchMetrics]:
        """获取最近的历史记录"""
        history = self._history
        if source:
            history = [h for h in history if h.source == source]
        return history[-limit:]
    
    def get_summary(self) -> dict:
        """获取汇总报告"""
        total_requests = sum(m.total_requests for m in self._metrics.values())
        total_success = sum(m.success_requests for m in self._metrics.values())
        
        return {
            'total_sources': len(self._metrics),
            'total_requests': total_requests,
            'total_success': total_success,
            'overall_success_rate': total_success / total_requests if total_requests > 0 else 0,
            'sources': {
                source: {
                    'requests': m.total_requests,
                    'success_rate': m.success_rate,
                    'avg_duration_ms': m.avg_duration_ms,
                    'last_error': m.last_error,
                }
                for source, m in self._metrics.items()
            }
        }
    
    def reset(self):
        """重置所有指标"""
        self._init()


# 便捷函数
def get_metrics_collector() -> MetricsCollector:
    """获取指标收集器实例"""
    return MetricsCollector()
