"""
回测数据桥接层
连接统一数据源与回测引擎
"""
import sys
import os
from typing import Dict, List, Any, Optional
import pandas as pd
from datetime import datetime

sys.path.insert(0, r'.')

from core.unified_data_source import create_data_source
from core.data_source_mapping import STANDARD_FIELDS


class BacktestDataBridge:
    """
    回测数据桥接器
    将统一数据源格式转换为回测引擎期望格式
    """
    
    def __init__(self, source_type: str = "tushare_daily"):
        """
        初始化桥接器
        
        Args:
            source_type: 数据源类型
        """
        self.source = create_data_source(source_type)
        self.data_cache = {}
    
    def load_data(self, codes: List[str], start_date: str, end_date: str) -> Dict[str, pd.DataFrame]:
        """
        加载多只股票数据
        
        Args:
            codes: 股票代码列表
            start_date: 开始日期 (YYYYMMDD)
            end_date: 结束日期 (YYYYMMDD)
            
        Returns:
            {code: DataFrame} 标准化数据
        """
        data_dict = {}
        
        for code in codes:
            try:
                df = self.source.get_daily_data(code, start_date, end_date)
                if not df.empty:
                    # 确保数据格式符合回测引擎要求
                    df = self._format_for_engine(df, code)
                    data_dict[code] = df
            except Exception as e:
                print(f"[WARN] 加载 {code} 数据失败: {e}")
        
        return data_dict
    
    def _format_for_engine(self, df: pd.DataFrame, code: str) -> pd.DataFrame:
        """
        格式化数据为回测引擎期望格式
        
        Args:
            df: 原始数据框
            code: 股票代码
            
        Returns:
            格式化后的数据框
        """
        # 复制数据避免修改原数据
        result = df.copy()
        
        # 确保必需字段存在
        required_fields = ['date', 'open', 'high', 'low', 'close', 'volume']
        for field in required_fields:
            if field not in result.columns:
                raise ValueError(f"缺少必需字段: {field}")
        
        # 确保日期格式正确
        if not pd.api.types.is_datetime64_any_dtype(result['date']):
            result['date'] = pd.to_datetime(result['date'])
        
        # 添加code字段（如果缺失）
        if 'code' not in result.columns:
            result['code'] = code
        
        # 确保数值类型正确
        numeric_fields = ['open', 'high', 'low', 'close', 'volume']
        for field in numeric_fields:
            if field in result.columns:
                result[field] = pd.to_numeric(result[field], errors='coerce')
        
        # 按日期排序
        result = result.sort_values('date').reset_index(drop=True)
        
        return result
    
    def get_price(self, code: str, date: datetime, field: str = 'close') -> Optional[float]:
        """
        获取指定日期价格
        
        Args:
            code: 股票代码
            date: 日期
            field: 价格字段
            
        Returns:
            价格或None
        """
        if code not in self.data_cache:
            return None
        
        df = self.data_cache[code]
        row = df[df['date'] == date]
        
        if row.empty:
            return None
        
        return float(row[field].iloc[0])
    
    def prepare_backtest_data(self, signals: List[Dict], 
                             lookback_days: int = 30,
                             lookahead_days: int = 10) -> Dict[str, pd.DataFrame]:
        """
        为回测准备数据
        
        Args:
            signals: 交易信号列表
            lookback_days: 向前看天数
            lookahead_days: 向后看天数
            
        Returns:
            股票数据字典
        """
        # 提取所有股票代码
        codes = list(set(s['ts_code'] for s in signals if s.get('ts_code')))
        
        if not codes:
            print("[WARN] 信号中无有效股票代码")
            return {}
        
        # 确定日期范围
        dates = [s['trade_date'] for s in signals if s.get('trade_date')]
        if dates:
            min_date = min(dates)
            max_date = max(dates)
            
            start = (datetime.strptime(min_date, '%Y%m%d') - 
                    pd.Timedelta(days=lookback_days)).strftime('%Y%m%d')
            end = (datetime.strptime(max_date, '%Y%m%d') + 
                  pd.Timedelta(days=lookahead_days)).strftime('%Y%m%d')
        else:
            start = (datetime.now() - pd.Timedelta(days=60)).strftime('%Y%m%d')
            end = datetime.now().strftime('%Y%m%d')
        
        print(f"[INFO] 准备回测数据: {len(codes)} 只股票, {start} ~ {end}")
        
        # 加载数据
        self.data_cache = self.load_data(codes, start, end)
        
        return self.data_cache


class SimpleDataSource:
    """
    简化版数据源
    适配回测引擎的简单数据接口
    """
    
    def __init__(self, data_dict: Dict[str, pd.DataFrame]):
        """
        初始化
        
        Args:
            data_dict: 股票数据字典 {code: DataFrame}
        """
        self.data = data_dict
    
    def get_data(self, code: str) -> Optional[pd.DataFrame]:
        """获取股票数据"""
        return self.data.get(code)
    
    def get_price(self, code: str, date: datetime, field: str = 'close') -> Optional[float]:
        """获取指定日期价格"""
        df = self.data.get(code)
        if df is None:
            return None
        
        row = df[df['date'] == date]
        if row.empty:
            return None
        
        return float(row[field].iloc[0])
    
    def get_date_range(self, code: str) -> tuple:
        """获取数据日期范围"""
        df = self.data.get(code)
        if df is None or df.empty:
            return None, None
        
        return df['date'].min(), df['date'].max()


def create_bridge(source_type: str = "tushare_daily") -> BacktestDataBridge:
    """创建数据桥接器"""
    return BacktestDataBridge(source_type)


# ==================== 测试 ====================

if __name__ == '__main__':
    print("="*60)
    print("回测数据桥接层测试")
    print("="*60)
    
    # 创建桥接器
    bridge = create_bridge("tushare_daily")
    print(f"桥接器创建成功")
    
    # 测试加载数据
    print("\n[测试1] 加载单只股票数据")
    codes = ['002261.SZ']
    data_dict = bridge.load_data(codes, '20260101', '20260418')
    print(f"加载成功: {len(data_dict)} 只股票")
    
    for code, df in data_dict.items():
        print(f"  {code}: {len(df)} 条记录")
        print(f"  列: {list(df.columns)}")
        print(f"  首行: {df.iloc[0].to_dict()}")
    
    # 测试准备回测数据
    print("\n[测试2] 准备回测数据")
    signals = [
        {'ts_code': '002261.SZ', 'trade_date': '20260410', 'signal': 1},
        {'ts_code': '603019.SH', 'trade_date': '20260410', 'signal': 1},
    ]
    
    data = bridge.prepare_backtest_data(signals, lookback_days=10, lookahead_days=5)
    print(f"准备完成: {len(data)} 只股票")
    for code, df in data.items():
        print(f"  {code}: {len(df)} 条记录, 日期范围 {df['date'].min()} ~ {df['date'].max()}")
    
    # 测试简化数据源
    print("\n[测试3] 简化数据源")
    simple_ds = SimpleDataSource(data)
    print(f"数据源创建成功")
    
    for code in data.keys():
        min_date, max_date = simple_ds.get_date_range(code)
        print(f"  {code}: {min_date} ~ {max_date}")
        
        # 获取特定日期价格
        test_date = data[code]['date'].iloc[-5]
        price = simple_ds.get_price(code, test_date)
        print(f"    {test_date.strftime('%Y-%m-%d')} 收盘价: {price}")
    
    print("\n" + "="*60)
    print("测试完成")
    print("="*60)
