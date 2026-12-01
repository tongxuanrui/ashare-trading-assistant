"""
统一数据源实现 - 使用数据源匹配表
支持多种上游数据源格式
"""
import sys
import os
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import pandas as pd

sys.path.insert(0, r'.')

import tushare as ts
from skills.tushare_data import get_daily_data
from core.data_source_mapping import (
    DataSourceType, 
    get_schema, 
    transform_data,
    DataTransformer,
    STANDARD_FIELDS
)


class UnifiedDataSource:
    """
    统一数据源
    自动识别并转换不同数据源格式
    """
    
    def __init__(self, source_type: str = "tushare_daily", token: Optional[str] = None):
        """
        初始化数据源
        
        Args:
            source_type: 数据源类型 (tushare_daily/akshare_daily/local_csv等)
            token: API Token
        """
        self.source_type = source_type
        self.schema = get_schema(source_type)
        self.transformer = DataTransformer(self.schema)
        
        # 初始化API
        self.token = token or os.getenv('TUSHARE_TOKEN')
        if self.token and 'tushare' in source_type:
            self.pro = ts.pro_api(self.token)
        else:
            self.pro = None
        
        # 缓存
        self._cache = {}
    
    def get_daily_data(self, code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取日线数据并转换为标准格式
        
        Args:
            code: 股票代码
            start_date: 开始日期 (YYYYMMDD)
            end_date: 结束日期 (YYYYMMDD)
            
        Returns:
            标准格式DataFrame
        """
        cache_key = f"{code}_{start_date}_{end_date}_{self.source_type}"
        
        if cache_key in self._cache:
            return self._cache[cache_key]
        
        try:
            # 根据数据源类型获取原始数据
            if 'tushare' in self.source_type:
                raw_df = self._fetch_from_tushare(code, start_date, end_date)
            elif 'akshare' in self.source_type:
                raw_df = self._fetch_from_akshare(code, start_date, end_date)
            elif 'local_csv' in self.source_type:
                raw_df = self._fetch_from_csv(code, start_date, end_date)
            else:
                raise ValueError(f"不支持的数据源: {self.source_type}")
            
            if raw_df is None or raw_df.empty:
                return pd.DataFrame()
            
            # 转换为标准格式
            std_df = self.transformer.transform(raw_df)
            
            # 验证
            if not self.transformer.validate(std_df):
                raise ValueError("数据转换后验证失败")
            
            # 缓存
            self._cache[cache_key] = std_df
            
            return std_df
            
        except Exception as e:
            print(f"[ERROR] 获取数据失败 {code}: {e}")
            return pd.DataFrame()
    
    def _fetch_from_tushare(self, code: str, start: str, end: str) -> pd.DataFrame:
        """从Tushare获取数据"""
        return get_daily_data(code, start, end)
    
    def _fetch_from_akshare(self, code: str, start: str, end: str) -> pd.DataFrame:
        """从AKShare获取数据"""
        # TODO: 实现AKShare数据获取
        raise NotImplementedError("AKShare数据源待实现")
    
    def _fetch_from_csv(self, code: str, start: str, end: str) -> pd.DataFrame:
        """从本地CSV获取数据"""
        # TODO: 实现CSV数据获取
        raise NotImplementedError("CSV数据源待实现")
    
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
    
    def get_standard_fields(self) -> Dict[str, str]:
        """获取标准字段说明"""
        return STANDARD_FIELDS.copy()


def create_data_source(source_type: str = "tushare_daily") -> UnifiedDataSource:
    """
    创建数据源实例
    
    Args:
        source_type: 数据源类型
        
    Returns:
        UnifiedDataSource实例
    """
    return UnifiedDataSource(source_type=source_type)


# ==================== 测试 ====================

if __name__ == '__main__':
    print("="*60)
    print("统一数据源测试")
    print("="*60)
    
    # 测试Tushare数据源
    print("\n[测试1] Tushare数据源")
    ds = create_data_source("tushare_daily")
    
    df = ds.get_daily_data('002261.SZ', '20260101', '20260418')
    print(f"  获取到 {len(df)} 条记录")
    
    if not df.empty:
        print(f"  列: {list(df.columns)}")
        print(f"  首行:\n{df.iloc[0].to_dict()}")
        print(f"  末行:\n{df.iloc[-1].to_dict()}")
    
    # 测试多股票数据获取
    print("\n[测试2] 多股票数据获取")
    signals = [
        {'ts_code': '002261.SZ', 'trade_date': '20260410'},
        {'ts_code': '603019.SH', 'trade_date': '20260410'},
    ]
    data_dict = ds.get_data_for_signals(signals, lookback_days=10)
    print(f"  获取到 {len(data_dict)} 只股票数据")
    for code, df in data_dict.items():
        print(f"    - {code}: {len(df)} 条记录")
    
    # 测试标准字段
    print("\n[测试3] 标准字段")
    fields = ds.get_standard_fields()
    for field, desc in fields.items():
        print(f"  - {field}: {desc}")
    
    print("\n" + "="*60)
    print("测试完成")
    print("="*60)
