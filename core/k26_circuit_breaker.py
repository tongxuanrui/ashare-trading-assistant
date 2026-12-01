"""K2.6熔断器 — 超时3次自动告警,不降级"""

import time, requests, threading
from datetime import datetime
from core.notification_gateway import enqueue_webhook

WEBHOOK = None

class K26CircuitBreaker:
    """K2.6调用保护: 3次超时→告警停止"""
    
    def __init__(self):
        self.failure_count = 0
        self.last_failure_time = None
        self.is_open = False       # 熔断状态
        self.reset_after = 300     # 5分钟后自动恢复
        self.max_failures = 3      # 最多3次失败
        self.total_calls = 0
        self.total_failures = 0
    
    def call(self, fn, *args, **kwargs):
        """执行K2.6调用,带熔断保护
        
        Returns:
            (result, error_msg)
        """
        if self.is_open:
            if (datetime.now() - self.last_failure_time).seconds < self.reset_after:
                return (None, 'CIRCUIT_OPEN')
            else:
                self.is_open = False
                self.failure_count = 0
        
        self.total_calls += 1
        
        for attempt in range(1, self.max_failures + 1):
            try:
                result = fn(*args, **kwargs)
                self.failure_count = 0
                return (result, None)
            except Exception as e:
                self.failure_count += 1
                self.total_failures += 1
                self.last_failure_time = datetime.now()
                error_msg = str(e)[:200]
                
                if self.failure_count >= self.max_failures:
                    self.is_open = True
                    self._alert(error_msg, self.failure_count)
                    return (None, f'CIRCUIT_OPEN: {error_msg}')
                
                # 还在重试, 短暂等待
                time.sleep(attempt * 2)
        
        return (None, 'MAX_RETRIES')
    
    def _alert(self, error_msg: str, count: int):
        """推飞书告警"""
        msg = f'[K2.6熔断] 连续{count}次调用失败,已自动停止\n错误: {error_msg}\n恢复时间: {(datetime.now().timestamp() + self.reset_after)}秒后'
        try:
            enqueue_webhook(WEBHOOK, json={'msg_type': 'text', 'content': {'text': msg}}, source=__name__)
        except:
            pass
    
    def stats(self):
        """获取统计"""
        return {
            'total_calls': self.total_calls,
            'total_failures': self.total_failures,
            'is_open': self.is_open,
            'failure_count': self.failure_count,
            'success_rate': round((1 - self.total_failures / max(self.total_calls, 1)) * 100, 1)
        }


# 全局单例
_breaker = K26CircuitBreaker()

def call_k26_safe(fn, *args, **kwargs):
    """安全调用K2.6(带熔断) — 替代直接sessions_spawn"""
    return _breaker.call(fn, *args, **kwargs)

def get_k26_stats():
    return _breaker.stats()


if __name__ == '__main__':
    # 测试: 模拟连续失败
    def fake_k26():
        raise TimeoutError('gateway timeout after 10000ms')
    
    for i in range(5):
        result, err = call_k26_safe(fake_k26)
        print(f'第{i+1}次: result={result} err={err}')
        print(f'  熔断器: {get_k26_stats()}')
