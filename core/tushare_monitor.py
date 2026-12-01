#!/usr/bin/env python3
"""
Tushare API监控包装器
自动记录所有Tushare调用到数据库
"""
import sys
sys.path.insert(0, r'.')

import os
import tushare as ts
import time
import logging
from functools import wraps
from typing import Any, Callable

from core.api_monitor import record_api_call

logger = logging.getLogger(__name__)

# 获取原始pro_api
_original_pro_api = ts.pro_api


def create_monitored_pro_api(token=None):
    """
    创建带监控的Tushare Pro API
    
    用法:
        from core.tushare_monitor import create_monitored_pro_api
        pro = create_monitored_pro_api()
        df = pro.daily(ts_code='000001.SZ')  # 自动记录
    """
    # 获取token
    if token is None:
        token = os.getenv('TUSHARE_TOKEN')
    
    # 创建原始pro实例
    pro = _original_pro_api(token)
    
    # 包装所有方法
    class MonitoredPro:
        def __init__(self, original_pro):
            self._pro = original_pro
        
        def __getattr__(self, name: str) -> Callable:
            """拦截所有API调用"""
            original_method = getattr(self._pro, name)
            
            @wraps(original_method)
            def monitored_method(*args, **kwargs):
                start_time = time.time()
                status = 'success'
                http_code = 200
                response_size = 0
                error_msg = ''
                
                try:
                    result = original_method(*args, **kwargs)
                    # 估算响应大小
                    if result is not None:
                        try:
                            import pandas as pd
                            if isinstance(result, pd.DataFrame):
                                response_size = len(result.to_json())
                            else:
                                response_size = len(str(result))
                        except:
                            pass
                    return result
                    
                except Exception as e:
                    status = 'error'
                    error_msg = str(e)
                    http_code = getattr(e, 'code', 500)
                    raise
                    
                finally:
                    duration_ms = int((time.time() - start_time) * 1000)
                    
                    # 记录参数摘要
                    params_summary = {}
                    if args:
                        params_summary['args'] = str(args)[:100]
                    if kwargs:
                        params_summary['kwargs'] = {k: str(v)[:50] for k, v in list(kwargs.items())[:3]}
                    
                    # 记录到数据库
                    record_api_call(
                        api_provider='tushare',
                        api_name=name,
                        params=params_summary,
                        status=status,
                        http_code=http_code,
                        response_size=response_size,
                        duration_ms=duration_ms,
                        error_msg=error_msg,
                        source='tushare_wrapper'
                    )
            
            return monitored_method
    
    return MonitoredPro(pro)


# 便捷函数：获取监控版pro
def get_pro():
    """获取带监控的Tushare Pro API"""
    return create_monitored_pro_api()


# 便捷函数：直接调用特定接口
def call_tushare_api(api_name: str, **kwargs):
    """
    调用Tushare API并记录
    
    用法:
        df = call_tushare_api('daily', ts_code='000001.SZ', start_date='20240101')
    """
    pro = get_pro()
    method = getattr(pro, api_name)
    return method(**kwargs)


# ============ 常用接口快捷方法 ============

def rt_k(ts_code: str, source: str = 'unknown'):
    """实时行情"""
    return call_tushare_api('rt_k', ts_code=ts_code)


def moneyflow(ts_code: str, source: str = 'unknown'):
    """资金流向"""
    return call_tushare_api('moneyflow', ts_code=ts_code)


def daily(ts_code: str = None, trade_date: str = None, start_date: str = None, end_date: str = None):
    """日线行情"""
    kwargs = {}
    if ts_code:
        kwargs['ts_code'] = ts_code
    if trade_date:
        kwargs['trade_date'] = trade_date
    if start_date:
        kwargs['start_date'] = start_date
    if end_date:
        kwargs['end_date'] = end_date
    return call_tushare_api('daily', **kwargs)


def index_daily(ts_code: str = None, trade_date: str = None):
    """指数日线"""
    kwargs = {}
    if ts_code:
        kwargs['ts_code'] = ts_code
    if trade_date:
        kwargs['trade_date'] = trade_date
    return call_tushare_api('index_daily', **kwargs)


def ths_daily(ts_code: str = None, trade_date: str = None):
    """同花顺板块行情"""
    kwargs = {}
    if ts_code:
        kwargs['ts_code'] = ts_code
    if trade_date:
        kwargs['trade_date'] = trade_date
    return call_tushare_api('ths_daily', **kwargs)


def limit_list_d(trade_date: str = None):
    """涨跌停数据"""
    kwargs = {}
    if trade_date:
        kwargs['trade_date'] = trade_date
    return call_tushare_api('limit_list_d', **kwargs)


def top_list(trade_date: str = None):
    """龙虎榜"""
    kwargs = {}
    if trade_date:
        kwargs['trade_date'] = trade_date
    return call_tushare_api('top_list', **kwargs)


def trade_cal(exchange: str = 'SSE', start_date: str = None, end_date: str = None):
    """交易日历"""
    kwargs = {'exchange': exchange}
    if start_date:
        kwargs['start_date'] = start_date
    if end_date:
        kwargs['end_date'] = end_date
    return call_tushare_api('trade_cal', **kwargs)


if __name__ == '__main__':
    # 测试
    print("Tushare监控包装器测试")
    
    try:
        # 测试实时行情
        df = rt_k('000001.SZ')
        print(f"✅ rt_k 调用成功，返回 {len(df)} 条数据")
    except Exception as e:
        print(f"❌ rt_k 调用失败: {e}")
    
    print("\n所有Tushare调用已记录到数据库")
