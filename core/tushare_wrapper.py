# -*- coding: utf-8 -*-
"""
Tushare API调用包装器

自动记录所有Tushare API调用到费用监控系统
用法:
    from core.tushare_wrapper import pro
    # 然后正常使用 pro.daily(), pro.rt_k() 等
"""

import sys
sys.path.insert(0, '.')

import os
import tushare as ts
from functools import wraps
from datetime import datetime

from core.api_usage_tracker import log_tushare_call


# 初始化tushare
TUSHARE_TOKEN = os.getenv('TUSHARE_TOKEN')
if not TUSHARE_TOKEN:
    try:
        TUSHARE_TOKEN = ts.get_token()
    except:
        pass

if TUSHARE_TOKEN:
    _pro = ts.pro_api(TUSHARE_TOKEN)
else:
    _pro = None
    print("Warning: TUSHARE_TOKEN not set")


class TrackedProAPI:
    """带调用记录的Tushare Pro API"""
    
    def __init__(self, pro_api):
        self._pro = pro_api
        self._call_count = 0
    
    def _track_call(self, api_name: str, params: dict, result, duration_ms: int, status: str = 'success'):
        """记录API调用"""
        try:
            response_size = len(str(result)) if result is not None else 0
            log_tushare_call(
                api_name=api_name,
                params=params,
                status=status,
                response_size=response_size,
                duration_ms=duration_ms,
                source='heartbeat' if 'heartbeat' in str(params) else 'user_query'
            )
        except Exception as e:
            # 记录失败不影响主流程
            pass
    
    def __getattr__(self, name: str):
        """拦截所有API调用"""
        if self._pro is None:
            raise RuntimeError("Tushare not initialized. Please set TUSHARE_TOKEN")
        
        original_func = getattr(self._pro, name)
        
        def wrapper(**kwargs):
            import time
            start = time.time()
            status = 'success'
            result = None
            
            try:
                result = original_func(**kwargs)
                return result
            except Exception as e:
                status = 'error'
                raise
            finally:
                duration_ms = int((time.time() - start) * 1000)
                self._track_call(name, kwargs, result, duration_ms, status)
        
        return wrapper


# 导出带跟踪的pro API
pro = TrackedProAPI(_pro) if _pro else None


def get_pro_api():
    """获取带调用记录的pro API"""
    if pro is None:
        raise RuntimeError("Tushare not initialized. Please set TUSHARE_TOKEN")
    return pro


# 便捷函数
def rt_k(ts_code: str, source: str = 'user_query'):
    """获取实时行情（带调用记录）"""
    import time
    start = time.time()
    
    try:
        result = _pro.rt_k(ts_code=ts_code)
        status = 'success'
        return result
    except Exception as e:
        status = 'error'
        raise
    finally:
        duration_ms = int((time.time() - start) * 1000)
        log_tushare_call(
            api_name='rt_k',
            params={'ts_code': ts_code},
            status=status,
            duration_ms=duration_ms,
            source=source
        )


def moneyflow(ts_code: str, source: str = 'user_query'):
    """获取资金流向（带调用记录）"""
    import time
    start = time.time()
    
    try:
        result = _pro.moneyflow(ts_code=ts_code)
        status = 'success'
        return result
    except Exception as e:
        status = 'error'
        raise
    finally:
        duration_ms = int((time.time() - start) * 1000)
        log_tushare_call(
            api_name='moneyflow',
            params={'ts_code': ts_code},
            status=status,
            duration_ms=duration_ms,
            source=source
        )


def daily(ts_code: str = None, trade_date: str = None, source: str = 'user_query'):
    """获取日线行情（带调用记录）"""
    import time
    start = time.time()
    
    params = {}
    if ts_code:
        params['ts_code'] = ts_code
    if trade_date:
        params['trade_date'] = trade_date
    
    try:
        result = _pro.daily(**params)
        status = 'success'
        return result
    except Exception as e:
        status = 'error'
        raise
    finally:
        duration_ms = int((time.time() - start) * 1000)
        log_tushare_call(
            api_name='daily',
            params=params,
            status=status,
            duration_ms=duration_ms,
            source=source
        )
