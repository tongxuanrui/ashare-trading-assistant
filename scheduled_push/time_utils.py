"""
时间窗口 + 交易日缓存
"""
from datetime import datetime, date

from .config import TIME_WINDOWS

_trade_day_cache: dict = {}


def is_in_window(window_name: str) -> bool:
    if window_name not in TIME_WINDOWS:
        return True
    (sh, sm), (eh, em) = TIME_WINDOWS[window_name]
    now = datetime.now()
    start = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
    end = now.replace(hour=eh, minute=em, second=0, microsecond=0)
    return start <= now <= end


def is_trade_day_cached() -> bool:
    today = date.today()
    if today not in _trade_day_cache:
        try:
            from core.trade_calendar import is_trade_day
            _trade_day_cache[today] = bool(is_trade_day())
        except Exception:
            # 周末直接返回 False，工作日默认 True
            _trade_day_cache[today] = today.weekday() < 5
        for k in list(_trade_day_cache):
            if k < today:
                del _trade_day_cache[k]
    return _trade_day_cache[today]
