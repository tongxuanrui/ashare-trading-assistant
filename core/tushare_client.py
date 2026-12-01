import sys


"""
Tushare Pro 客户端 — 统一封装限频、缓存、错误重试

所有模块通过此文件访问 Tushare API，不再各自初始化。
"""

import time
import logging
import tushare as ts
import pandas as pd
from functools import lru_cache
from core.config import get_tushare_token

logger = logging.getLogger(__name__)

_pro = None
_last_call_time = 0.0
_CALL_INTERVAL = 0.3  # Tushare 限频最小间隔（秒）
_MAX_RETRIES = 2

# 简易内存缓存（带过期时间）
_cache = {}
_cache_time = {}
_CACHE_MAX = 500
_CACHE_TTL = 300  # 缓存过期时间：5分钟


def _get_cache(key):
    """获取缓存，检查是否过期"""
    if key not in _cache:
        return None
    
    # 检查是否过期
    if key in _cache_time:
        elapsed = time.time() - _cache_time[key]
        if elapsed > _CACHE_TTL:
            # 过期，清理
            del _cache[key]
            del _cache_time[key]
            return None
    
    return _cache[key]


def _set_cache(key, value):
    """设置缓存，记录时间"""
    global _cache, _cache_time
    
    # 清理过期缓存
    now = time.time()
    expired_keys = [k for k, t in _cache_time.items() if now - t > _CACHE_TTL]
    for k in expired_keys:
        if k in _cache:
            del _cache[k]
        if k in _cache_time:
            del _cache_time[k]
    
    # 如果缓存满了，清理最旧的
    if len(_cache) >= _CACHE_MAX:
        oldest_key = min(_cache_time, key=_cache_time.get)
        del _cache[oldest_key]
        del _cache_time[oldest_key]
    
    _cache[key] = value
    _cache_time[key] = time.time()


def get_pro():
    """获取或初始化 Tushare Pro API 单例"""
    global _pro
    if _pro is not None:
        return _pro
    token = get_tushare_token()
    if not token:
        raise RuntimeError('TUSHARE_TOKEN 未配置。请在环境变量或 scripts/config.json 中设置。')
    _pro = ts.pro_api(token=token)
    return _pro


def _throttle():
    """限频控制"""
    global _last_call_time
    elapsed = time.time() - _last_call_time
    if elapsed < _CALL_INTERVAL:
        time.sleep(_CALL_INTERVAL - elapsed)
    _last_call_time = time.time()


def _make_cache_key(method_name, kwargs):
    """生成缓存键"""
    sorted_items = sorted(kwargs.items())
    return f"{method_name}:{sorted_items}"


def ts_call(method_name, use_cache=True, **kwargs):
    """
    统一 Tushare API 调用入口

    Args:
        method_name: API 方法名，如 'daily', 'moneyflow', 'rt_k'
        use_cache: 是否使用缓存（对同一交易日的相同查询）
        **kwargs: API 参数

    Returns:
        pd.DataFrame
    """
    # 缓存检查（使用新的过期机制）
    cache_key = _make_cache_key(method_name, kwargs)
    if use_cache:
        cached = _get_cache(cache_key)
        if cached is not None:
            logger.debug(f'缓存命中: {method_name}')
            return cached

    pro = get_pro()
    api_func = getattr(pro, method_name, None)
    if api_func is None:
        raise AttributeError(f'Tushare Pro API 不存在方法: {method_name}')

    last_err = None
    for attempt in range(_MAX_RETRIES + 1):
        try:
            _throttle()
            df = api_func(**kwargs)
            if df is None:
                df = pd.DataFrame()
            # 写入缓存（使用新的缓存机制）
            if use_cache:
                _set_cache(cache_key, df)
            return df
        except Exception as e:
            last_err = e
            if attempt < _MAX_RETRIES:
                wait = (attempt + 1) * 2
                logger.warning(f'Tushare {method_name} 第{attempt+1}次失败，{wait}秒后重试: {e}')
                time.sleep(wait)

    logger.error(f'Tushare {method_name} 调用失败（已重试{_MAX_RETRIES}次）: {last_err}')
    return pd.DataFrame()


def clear_cache():
    """清空缓存"""
    global _cache, _cache_time
    _cache = {}
    _cache_time = {}
    logger.info('缓存已清空')


# ============ 常用快捷方法 ============

def _is_trading_hours():
    """检查是否在交易时段（9:30-11:30, 13:00-15:00）"""
    from datetime import datetime
    now = datetime.now()
    hour, minute = now.hour, now.minute
    time_val = hour * 100 + minute
    # 交易时段：930-1130, 1300-1500
    return (930 <= time_val <= 1130) or (1300 <= time_val <= 1500)


def get_daily(ts_code, start_date='', end_date='', trade_date='', fields='', force=False):
    """
    获取日线行情（历史数据，滞后一天）
    
    警告：盘中（9:30-11:30, 13:00-15:00）禁止使用此接口！
    盘中请使用 get_rt_k() 获取实时数据。
    
    Args:
        force: 强制在交易时段使用（需明确知道自己在做什么）
    """
    # 检查是否在交易时段
    if _is_trading_hours() and not force:
        error_msg = f"[tushare_client] 错误：交易时段禁止调用 get_daily()！code={ts_code}"
        logger.error(error_msg)
        raise RuntimeError(error_msg + " 请使用 get_rt_k() 获取实时数据")
    
    kwargs = {'ts_code': ts_code}
    if start_date:
        kwargs['start_date'] = start_date
    if end_date:
        kwargs['end_date'] = end_date
    if trade_date:
        kwargs['trade_date'] = trade_date
    if fields:
        kwargs['fields'] = fields
    return ts_call('daily', **kwargs)


def get_daily_all(trade_date, fields='ts_code,trade_date,close,open,high,low,vol,amount,pct_chg,pre_close'):
    """获取全市场日线"""
    return ts_call('daily', trade_date=trade_date, fields=fields)


def get_daily_basic(trade_date, fields='ts_code,turnover_rate,volume_ratio,pe,pb,ps,total_mv,circ_mv'):
    """获取估值指标"""
    return ts_call('daily_basic', trade_date=trade_date, fields=fields)


def get_moneyflow(ts_code, trade_date):
    """获取个股资金流向"""
    return ts_call('moneyflow', ts_code=ts_code, trade_date=trade_date)


def get_stock_basic(fields='ts_code,name,market,list_date,list_status'):
    """获取股票基本信息"""
    return ts_call('stock_basic', use_cache=True, fields=fields)


def get_rt_k(ts_code):
    """获取实时行情"""
    return ts_call('rt_k', use_cache=False, ts_code=ts_code)


def get_adj_factor(ts_code, start_date='', end_date='', trade_date=''):
    """
    获取复权因子
    
    前复权公式：price * adj_factor / latest_adj_factor
    """
    kwargs = {'ts_code': ts_code}
    if start_date:
        kwargs['start_date'] = start_date
    if end_date:
        kwargs['end_date'] = end_date
    if trade_date:
        kwargs['trade_date'] = trade_date
    return ts_call('adj_factor', **kwargs)


def _apply_qfq(df, adj_df):
    """
    合并复权因子并计算前复权价格
    
    Args:
        df: daily 数据 DataFrame（须含 trade_date, close/open/high/low/pre_close）
        adj_df: adj_factor 数据 DataFrame（须含 trade_date, adj_factor）
    
    Returns:
        带 _qfq 后缀列的 DataFrame
    """
    if df is None or df.empty or adj_df is None or adj_df.empty:
        return df
    
    # 确保类型一致
    df = df.copy()
    adj = adj_df[['trade_date', 'adj_factor']].copy()
    adj['trade_date'] = adj['trade_date'].astype(str)
    df['trade_date'] = df['trade_date'].astype(str)
    
    df = df.merge(adj, on='trade_date', how='left')
    if 'adj_factor' not in df.columns or df['adj_factor'].isna().all():
        return df
    
    latest_factor = df['adj_factor'].iloc[-1]
    if not latest_factor or latest_factor <= 0:
        return df
    
    ratio = df['adj_factor'] / latest_factor
    price_cols = ['close', 'open', 'high', 'low', 'pre_close']
    for col in price_cols:
        if col in df.columns:
            df[f'{col}_qfq'] = df[col] * ratio
    
    return df


def get_daily_qfq(ts_code, start_date='', end_date='', trade_date='', fields=''):
    """
    获取前复权日线行情
    
    在 get_daily() 基础上自动合并 adj_factor 计算前复权价格。
    新增列：close_qfq, open_qfq, high_qfq, low_qfq, pre_close_qfq
    
    Args:
        ts_code: 股票代码
        start_date: 开始日期
        end_date: 结束日期
        trade_date: 单个交易日（与start_date/end_date互斥）
        fields: 字段列表（默认全部）
    
    Returns:
        DataFrame 包含前复权价格列
    """
    # 1. 获取日线数据
    daily_fields = fields or 'ts_code,trade_date,open,high,low,close,pre_close,change,pct_chg,vol,amount'
    df = get_daily(ts_code, start_date=start_date, end_date=end_date, 
                   trade_date=trade_date, fields=daily_fields)
    
    if df is None or df.empty:
        return df
    
    # 2. 获取复权因子
    adj_df = get_adj_factor(ts_code, start_date=start_date, end_date=end_date, trade_date=trade_date)
    
    # 3. 合并计算前复权价格
    return _apply_qfq(df, adj_df)
