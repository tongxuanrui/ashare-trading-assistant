"""
A股交易日历 — 2026年全年交易日枚举

不依赖tushare，不依赖缓存，不依赖网络。
唯一数据源，全系统共用。
"""

import json
import os
from datetime import date, datetime

# 2026年A股交易日（预计算：所有工作日 - 法定节假日）
TRADING_DAYS_2026 = set()

# 2026年中国法定节假日（休市日期）
HOLIDAYS_2026 = {
    # 元旦: 1月1-2日
    '2026-01-01', '2026-01-02',
    # 春节: 2月16-20日
    '2026-02-16', '2026-02-17', '2026-02-18', '2026-02-19', '2026-02-20',
    # 清明节: 4月6日
    '2026-04-06',
    # 劳动节: 5月1-5日
    '2026-05-01', '2026-05-02', '2026-05-03', '2026-05-04', '2026-05-05',
    # 端午节: 6月20日
    '2026-06-20',
    # 中秋节: 9月25日
    '2026-09-25',
    # 国庆节: 10月1-7日
    '2026-10-01', '2026-10-02', '2026-10-03', '2026-10-04',
    '2026-10-05', '2026-10-06', '2026-10-07',
}

# 预生成全年交易日
_d = date(2026, 1, 1)
_end = date(2026, 12, 31)
while _d <= _end:
    ds = _d.isoformat()
    # 工作日且非节假日 = 交易日
    if _d.weekday() < 5 and ds not in HOLIDAYS_2026:
        TRADING_DAYS_2026.add(ds)
    _d = _d.replace(day=_d.day)  # no-op iterator
    from datetime import timedelta
    _d += timedelta(days=1)

# 修正：正确迭代
TRADING_DAYS_2026.clear()
_d = date(2026, 1, 1)
while _d <= _end:
    ds = _d.isoformat()
    if _d.weekday() < 5 and ds not in HOLIDAYS_2026:
        TRADING_DAYS_2026.add(ds)
    _d = _d + timedelta(days=1)


def is_trade_day(d: date = None) -> bool:
    """
    判断是否为A股交易日
    
    Args:
        d: 日期，默认今天
    
    Returns:
        bool — 是否为交易日
    
    纯本地计算，不调API，不依赖网络。
    """
    if d is None:
        d = date.today()
    return d.isoformat() in TRADING_DAYS_2026


def get_next_trade_day(d: date = None) -> date:
    """获取下一个交易日"""
    if d is None:
        d = date.today()
    d += timedelta(days=1)
    while not is_trade_day(d):
        d += timedelta(days=1)
    return d


def get_trading_days_count(year: int = 2026) -> int:
    """获取全年交易天数"""
    return len(TRADING_DAYS_2026)


# 导出预计算常量供外部直接使用
__all__ = ['is_trade_day', 'get_next_trade_day', 'TRADING_DAYS_2026', 'HOLIDAYS_2026']
