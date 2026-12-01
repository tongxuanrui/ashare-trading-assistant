"""
交易日历模块 - 简化版

直接使用 tushare 查询，不缓存，不复杂化
"""
from datetime import datetime, timedelta

# 2026年A股休市日期（tushare不可用时的兜底）
_HOLIDAYS_2026 = {
    "20260101",
    "20260216", "20260217", "20260218", "20260219", "20260220",
    "20260404", "20260405", "20260406",
    "20260501", "20260502", "20260503", "20260504", "20260505",
    "20260619", "20260620", "20260621",
    "20260924", "20260925", "20260926",
    "20261001", "20261002", "20261003", "20261004",
    "20261005", "20261006", "20261007",
}

def _is_holiday_fallback(date_str: str) -> bool:
    if date_str in _HOLIDAYS_2026:
        return True
    dt = datetime.strptime(date_str, '%Y%m%d')
    return dt.weekday() >= 5


def is_trade_day(date_str=None):
    """判断某天是否为交易日
    
    Args:
        date_str: 日期字符串 YYYYMMDD，默认今天
    
    Returns:
        bool - 是否为交易日
    """
    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    
    try:
        import os
        import tushare as ts
        
        token = os.getenv('TUSHARE_TOKEN')
        if not token:
            return not _is_holiday_fallback(date_str)
        
        pro = ts.pro_api(token)
        df = pro.trade_cal(exchange='SSE', start_date=date_str, end_date=date_str)
        
        if df.empty:
            return False
        
        return df.iloc[0]['is_open'] == 1
        
    except Exception as e:
        # API失败时，用本地节假日兜底
        return not _is_holiday_fallback(date_str)


def skip_on_holiday():
    """检查今天是否为交易日
    
    Returns:
        tuple (is_trade, message)
    """
    today = datetime.now().strftime('%Y%m%d')
    
    # 先检查周末
    dt = datetime.now()
    from utils.trading_day import is_trading_day
    if not is_trading_day(dt.strftime('%Y%m%d')):
        return False, 'HEARTBEAT_OK (周末)'
    
    # 检查节假日
    if is_trade_day(today):
        return True, '交易日，正常执行'
    else:
        return False, 'HEARTBEAT_OK (节假日)'


def get_next_trade_day(date_str=None):
    """获取下一个交易日"""
    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    
    dt = datetime.strptime(date_str, '%Y%m%d')
    
    for i in range(1, 10):
        next_dt = dt + timedelta(days=i)
        next_str = next_dt.strftime('%Y%m%d')
        if is_trade_day(next_str):
            return next_str
    
    return None


def get_prev_trade_day(date_str=None):
    """获取上一个交易日"""
    if date_str is None:
        date_str = datetime.now().strftime('%Y%m%d')
    
    dt = datetime.strptime(date_str, '%Y%m%d')
    
    for i in range(1, 10):
        prev_dt = dt - timedelta(days=i)
        prev_str = prev_dt.strftime('%Y%m%d')
        if is_trade_day(prev_str):
            return prev_str
    
    return None


def is_trading_hours():
    """判断当前是否在交易时段（09:30-11:30 或 13:00-15:00）"""
    from datetime import time
    now = datetime.now().time()
    morning = time(9, 30) <= now <= time(11, 30)
    afternoon = time(13, 0) <= now <= time(15, 0)
    return morning or afternoon


def is_pre_market():
    """判断是否在盘前时段（09:00-09:25）"""
    from datetime import time
    now = datetime.now().time()
    return time(9, 0) <= now <= time(9, 25)


def is_post_market():
    """判断是否在收盘后时段（15:05-15:30）"""
    from datetime import time
    now = datetime.now().time()
    return time(15, 5) <= now <= time(15, 30)
