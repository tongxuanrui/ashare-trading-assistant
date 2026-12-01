"""
回测数据源实现 - 使用Tushare历史数据
为回测引擎提供真实历史数据
"""
import sys
import os
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import pandas as pd

sys.path.insert(0, r'.')

import tushare as ts
from skills.tushare_data import get_daily_data


class TushareDataSource:
    """
    Tushare数据源适配器
    为回测引擎提供历史日线数据
    """
    
    def __init__(self, token: Optional[str] = None):
        """
        初始化数据源
        
        Args:
            token: Tushare API Token，默认从环境变量获取
        """
        self.token = token or os.getenv('TUSHARE_TOKEN')
        if self.token:
            self.pro = ts.pro_api(self.token)
        else:
            self.pro = None
            print("[WARN] TUSHARE_TOKEN 未设置")
        
        # 缓存数据
        self._cache = {}
    
    def get_daily_data(self, ts_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取日线数据
        
        Args:
            ts_code: 股票代码 (如 '002261.SZ')
            start_date: 开始日期 (YYYYMMDD)
            end_date: 结束日期 (YYYYMMDD)
            
        Returns:
            DataFrame with columns: trade_date, open, high, low, close, vol, amount
        """
        cache_key = f"{ts_code}_{start_date}_{end_date}"
        
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        try:
            # 使用skills.tushare_data获取数据
            df = get_daily_data(ts_code, start_date, end_date)
            
            if df is None or df.empty:
                print(f"[WARN] 无数据: {ts_code}")
                return pd.DataFrame()
            
            # 标准化列名
            df = df.rename(columns={
                'trade_date': 'date',
                'vol': 'volume',
                'amount': 'turnover'
            })
            
            # 确保日期格式正确
            df['date'] = pd.to_datetime(df['date'])
            df = df.sort_values('date')
            
            # 缓存
            self._cache[cache_key] = df
            
            return df
            
        except Exception as e:
            print(f"[ERROR] 获取数据失败 {ts_code}: {e}")
            return pd.DataFrame()
    
    def get_data_for_signals(self, signals: List[Dict], lookback_days: int = 30) -> Dict[str, pd.DataFrame]:
        """
        为选股信号获取历史数据
        
        Args:
            signals: 选股信号列表
            lookback_days: 回测向前看的天数
            
        Returns:
            {股票代码: DataFrame}
        """
        data_dict = {}
        
        # 获取所有涉及的股票
        codes = set(s['ts_code'] for s in signals if s.get('ts_code'))
        
        # 确定日期范围
        dates = [s['trade_date'] for s in signals if s.get('trade_date')]
        if dates:
            min_date = min(dates)
            max_date = max(dates)
            
            # 转换日期格式
            start = (datetime.strptime(min_date, '%Y%m%d') - timedelta(days=lookback_days)).strftime('%Y%m%d')
            end = (datetime.strptime(max_date, '%Y%m%d') + timedelta(days=lookback_days)).strftime('%Y%m%d')
        else:
            start = (datetime.now() - timedelta(days=60)).strftime('%Y%m%d')
            end = datetime.now().strftime('%Y%m%d')
        
        print(f"[INFO] 获取 {len(codes)} 只股票数据: {start} ~ {end}")
        
        for code in codes:
            df = self.get_daily_data(code, start, end)
            if not df.empty:
                data_dict[code] = df
        
        return data_dict


def create_tushare_data_source() -> TushareDataSource:
    """创建Tushare数据源实例"""
    return TushareDataSource()


# 测试
if __name__ == '__main__':
    print("="*60)
    print("Tushare数据源测试")
    print("="*60)
    
    ds = create_tushare_data_source()
    
    # 测试获取单只股票数据
    print("\n[测试1] 获取单只股票数据")
    df = ds.get_daily_data('002261.SZ', '20260101', '20260418')
    print(f"  获取到 {len(df)} 条记录")
    if not df.empty:
        print(f"  列: {list(df.columns)}")
        print(f"  最新: {df.iloc[-1].to_dict()}")
    
    # 测试获取多只股票数据
    print("\n[测试2] 获取多只股票数据")
    signals = [
        {'ts_code': '002261.SZ', 'trade_date': '20260410'},
        {'ts_code': '603019.SH', 'trade_date': '20260410'},
    ]
    data_dict = ds.get_data_for_signals(signals, lookback_days=10)
    print(f"  获取到 {len(data_dict)} 只股票数据")
    for code, df in data_dict.items():
        print(f"    - {code}: {len(df)} 条记录")
    
    print("\n" + "="*60)
    print("测试完成")
    print("="*60)
