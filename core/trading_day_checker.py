"""
交易日判断模块
使用Tushare接口 + 本地缓存
"""
import os
import json
from datetime import datetime, timedelta
from pathlib import Path

# 2026年A股休市日期（tushare不可用时的兜底）
_HOLIDAYS_2026 = {
    "20260101",  # 元旦
    "20260216", "20260217", "20260218", "20260219", "20260220",  # 春节(2026年)
    "20260404", "20260405", "20260406",  # 清明
    "20260501", "20260502", "20260503", "20260504", "20260505",  # 劳动节
    "20260619", "20260620", "20260621",  # 端午
    "20260924", "20260925", "20260926",  # 中秋
    "20261001", "20261002", "20261003", "20261004",
    "20261005", "20261006", "20261007",  # 国庆
}

def _is_holiday_fallback(date_str: str) -> bool:
    """tushare不可用时的兜底判断：周末或已知节假日"""
    if date_str in _HOLIDAYS_2026:
        return True
    dt = datetime.strptime(date_str, '%Y%m%d')
    return dt.weekday() >= 5  # 周六/周日

class TradingDayChecker:
    """交易日检查器 - Tushare + 本地缓存"""
    
    def __init__(self, cache_dir='./cache'):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)
        self.cache_file = self.cache_dir / 'trading_days.json'
        self.cache = self._load_cache()
        self.tushare_token = os.getenv('TUSHARE_TOKEN')
    
    def _load_cache(self):
        """加载缓存"""
        if self.cache_file.exists():
            with open(self.cache_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {}
    
    def _save_cache(self):
        """保存缓存"""
        with open(self.cache_file, 'w', encoding='utf-8') as f:
            json.dump(self.cache, f, ensure_ascii=False, indent=2)
    
    def is_trading_day(self, date_str=None):
        """
        判断是否是交易日
        
        Args:
            date_str: 日期字符串(YYYYMMDD)，默认今天
            
        Returns:
            bool: True是交易日，False不是
        """
        if date_str is None:
            date_str = datetime.now().strftime('%Y%m%d')
        
        # 1. 先查缓存（已知节假日直接覆盖缓存，防止旧缓存误判）
        if _is_holiday_fallback(date_str):
            return False
        if date_str in self.cache:
            return self.cache[date_str]

        # 2. 缓存没有，调Tushare接口
        result = self._query_tushare(date_str)

        # 3. 存入缓存（强制转 Python bool，避免 numpy bool 序列化失败）
        self.cache[date_str] = bool(result)
        self._save_cache()
        
        return result
    
    def _query_tushare(self, date_str):
        """查询Tushare接口"""
        try:
            import tushare as ts
            
            if not self.tushare_token:
                return not _is_holiday_fallback(date_str)
            
            ts.set_token(self.tushare_token)
            pro = ts.pro_api()
            
            df = pro.trade_cal(start_date=date_str, end_date=date_str)
            if df is not None and not df.empty:
                return df.iloc[0]['is_open'] == 1
            
            return False
            
        except Exception as e:
            print(f'[TradingDayChecker] Tushare查询失败: {e}')
            return not _is_holiday_fallback(date_str)
    
    def get_next_trading_day(self, date_str=None):
        """获取下一个交易日"""
        if date_str is None:
            date = datetime.now()
        else:
            date = datetime.strptime(date_str, '%Y%m%d')
        
        # 从明天开始找
        next_day = date + timedelta(days=1)
        while not self.is_trading_day(next_day.strftime('%Y%m%d')):
            next_day += timedelta(days=1)
        
        return next_day.strftime('%Y%m%d')
    
    def get_prev_trading_day(self, date_str=None):
        """获取上一个交易日"""
        if date_str is None:
            date = datetime.now()
        else:
            date = datetime.strptime(date_str, '%Y%m%d')
        
        # 从昨天开始找
        prev_day = date - timedelta(days=1)
        while not self.is_trading_day(prev_day.strftime('%Y%m%d')):
            prev_day -= timedelta(days=1)
        
        return prev_day.strftime('%Y%m%d')

# 全局实例
trading_day_checker = TradingDayChecker()

# 便捷函数
def is_trading_day(date_str=None):
    """判断是否是交易日"""
    return trading_day_checker.is_trading_day(date_str)

def get_next_trading_day(date_str=None):
    """获取下一个交易日"""
    return trading_day_checker.get_next_trading_day(date_str)

def get_prev_trading_day(date_str=None):
    """获取上一个交易日"""
    return trading_day_checker.get_prev_trading_day(date_str)
