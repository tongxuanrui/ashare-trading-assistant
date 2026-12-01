"""
数据源匹配表 - 统一上游数据源格式
解决各类数据源字段名、格式不一致问题
"""
from typing import Dict, Callable, List, Any
import pandas as pd
from dataclasses import dataclass
from enum import Enum


class DataSourceType(Enum):
    """数据源类型"""
    TUSHARE = "tushare"
    AKSHARE = "akshare"
    LOCAL_CSV = "local_csv"
    DATABASE = "database"
    BAOSTOCK = "baostock"
    YFINANCE = "yfinance"


@dataclass
class FieldMapping:
    """字段映射定义"""
    source_field: str          # 源字段名
    target_field: str          # 目标字段名（标准格式）
    transform: Callable = None # 转换函数
    required: bool = True      # 是否必需


@dataclass
class DataSourceSchema:
    """数据源Schema定义"""
    name: str                           # 数据源名称
    source_type: DataSourceType         # 类型
    field_mappings: List[FieldMapping]  # 字段映射列表
    date_format: str = "%Y%m%d"         # 日期格式
    code_suffix: bool = True            # 是否有后缀(.SZ/.SH)
    extra_params: Dict = None           # 额外参数


# ==================== 标准字段定义 ====================
# 回测引擎期望的标准字段格式
STANDARD_FIELDS = {
    'date': '交易日期 (datetime)',
    'code': '股票代码 (str, 如 002261.SZ)',
    'open': '开盘价 (float)',
    'high': '最高价 (float)',
    'low': '最低价 (float)',
    'close': '收盘价 (float)',
    'volume': '成交量 (int/float)',
    'amount': '成交额 (float)',
    'turnover': '换手率 (float, 可选)',
    'adj_factor': '复权因子 (float, 可选)',
}


# ==================== 各数据源Schema定义 ====================

# Tushare Pro 日线数据
TUSHARE_DAILY_SCHEMA = DataSourceSchema(
    name="Tushare Pro Daily",
    source_type=DataSourceType.TUSHARE,
    date_format="%Y%m%d",
    code_suffix=True,
    field_mappings=[
        FieldMapping("trade_date", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("ts_code", "code"),  # 已有后缀
        FieldMapping("open", "open", lambda x: float(x)),
        FieldMapping("high", "high", lambda x: float(x)),
        FieldMapping("low", "low", lambda x: float(x)),
        FieldMapping("close", "close", lambda x: float(x)),
        FieldMapping("vol", "volume", lambda x: float(x)),
        FieldMapping("amount", "amount", lambda x: float(x)),
        FieldMapping("turnover_rate", "turnover", lambda x: float(x) if pd.notna(x) else None, required=False),
        FieldMapping("adj_factor", "adj_factor", lambda x: float(x) if pd.notna(x) else 1.0, required=False),
    ]
)

# Tushare 实时行情 (rt_k)
TUSHARE_RT_SCHEMA = DataSourceSchema(
    name="Tushare Realtime",
    source_type=DataSourceType.TUSHARE,
    date_format="%Y%m%d %H:%M:%S",
    code_suffix=True,
    field_mappings=[
        FieldMapping("trade_time", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("ts_code", "code"),
        FieldMapping("open", "open"),
        FieldMapping("high", "high"),
        FieldMapping("low", "low"),
        FieldMapping("close", "close"),
        FieldMapping("vol", "volume"),
        FieldMapping("amount", "amount"),
    ]
)

# AKShare 日线数据
AKSHARE_DAILY_SCHEMA = DataSourceSchema(
    name="AKShare Daily",
    source_type=DataSourceType.AKSHARE,
    date_format="%Y-%m-%d",
    code_suffix=False,  # AKShare通常不带后缀
    field_mappings=[
        FieldMapping("日期", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("股票代码", "code", lambda x: f"{x}.{'SZ' if x.startswith('0') or x.startswith('3') else 'SH'}"),
        FieldMapping("开盘", "open"),
        FieldMapping("最高", "high"),
        FieldMapping("最低", "low"),
        FieldMapping("收盘", "close"),
        FieldMapping("成交量", "volume"),
        FieldMapping("成交额", "amount"),
        FieldMapping("换手率", "turnover", required=False),
    ]
)

# 本地CSV (常见格式)
LOCAL_CSV_SCHEMA = DataSourceSchema(
    name="Local CSV Standard",
    source_type=DataSourceType.LOCAL_CSV,
    date_format="%Y-%m-%d",
    code_suffix=True,
    field_mappings=[
        FieldMapping("date", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("Date", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("trade_date", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("code", "code"),
        FieldMapping("Code", "code"),
        FieldMapping("ts_code", "code"),
        FieldMapping("open", "open"),
        FieldMapping("Open", "open"),
        FieldMapping("high", "high"),
        FieldMapping("High", "high"),
        FieldMapping("low", "low"),
        FieldMapping("Low", "low"),
        FieldMapping("close", "close"),
        FieldMapping("Close", "close"),
        FieldMapping("volume", "volume"),
        FieldMapping("Volume", "volume"),
        FieldMapping("vol", "volume"),
        FieldMapping("amount", "amount"),
        FieldMapping("Amount", "amount"),
    ]
)

# 数据库标准格式
DATABASE_SCHEMA = DataSourceSchema(
    name="Database Standard",
    source_type=DataSourceType.DATABASE,
    date_format="%Y-%m-%d %H:%M:%S",
    code_suffix=True,
    field_mappings=[
        FieldMapping("trade_time", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("ts_code", "code"),
        FieldMapping("open", "open"),
        FieldMapping("high", "high"),
        FieldMapping("low", "low"),
        FieldMapping("close", "close"),
        FieldMapping("volume", "volume"),
        FieldMapping("amount", "amount"),
    ]
)

# Baostock 数据
BAOSTOCK_SCHEMA = DataSourceSchema(
    name="Baostock",
    source_type=DataSourceType.BAOSTOCK,
    date_format="%Y-%m-%d",
    code_suffix=False,
    field_mappings=[
        FieldMapping("date", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("code", "code", lambda x: f"{x}.{'SZ' if x.startswith('0') or x.startswith('3') else 'SH'}"),
        FieldMapping("open", "open"),
        FieldMapping("high", "high"),
        FieldMapping("low", "low"),
        FieldMapping("close", "close"),
        FieldMapping("volume", "volume"),
        FieldMapping("amount", "amount"),
        FieldMapping("turn", "turnover", required=False),
        FieldMapping("pctChg", "pct_chg", required=False),
    ]
)

# Yahoo Finance
YFINANCE_SCHEMA = DataSourceSchema(
    name="Yahoo Finance",
    source_type=DataSourceType.YFINANCE,
    date_format="%Y-%m-%d",
    code_suffix=False,
    field_mappings=[
        FieldMapping("Date", "date", lambda x: pd.to_datetime(x)),
        FieldMapping("Open", "open"),
        FieldMapping("High", "high"),
        FieldMapping("Low", "low"),
        FieldMapping("Close", "close"),
        FieldMapping("Volume", "volume"),
        FieldMapping("Adj Close", "adj_close", required=False),
    ]
)


# ==================== Schema注册表 ====================
SCHEMA_REGISTRY: Dict[str, DataSourceSchema] = {
    "tushare_daily": TUSHARE_DAILY_SCHEMA,
    "tushare_rt": TUSHARE_RT_SCHEMA,
    "akshare_daily": AKSHARE_DAILY_SCHEMA,
    "local_csv": LOCAL_CSV_SCHEMA,
    "database": DATABASE_SCHEMA,
    "baostock": BAOSTOCK_SCHEMA,
    "yfinance": YFINANCE_SCHEMA,
}


def get_schema(name: str) -> DataSourceSchema:
    """获取Schema定义"""
    if name not in SCHEMA_REGISTRY:
        raise ValueError(f"未知数据源: {name}，可用: {list(SCHEMA_REGISTRY.keys())}")
    return SCHEMA_REGISTRY[name]


def list_schemas() -> List[str]:
    """列出所有可用Schema"""
    return list(SCHEMA_REGISTRY.keys())


# ==================== 数据转换器 ====================

class DataTransformer:
    """
    数据转换器
    将不同数据源格式转换为标准格式
    """
    
    def __init__(self, schema: DataSourceSchema):
        self.schema = schema
    
    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        转换数据框为标准格式
        
        Args:
            df: 原始数据框
            
        Returns:
            标准化后的数据框
        """
        result = {}
        
        for mapping in self.schema.field_mappings:
            if mapping.source_field in df.columns:
                values = df[mapping.source_field]
                
                # 应用转换函数
                if mapping.transform:
                    try:
                        values = values.apply(mapping.transform)
                    except Exception as e:
                        if mapping.required:
                            raise ValueError(f"转换字段 {mapping.source_field} 失败: {e}")
                        values = None
                
                result[mapping.target_field] = values
            elif mapping.required:
                raise ValueError(f"缺少必需字段: {mapping.source_field}")
        
        return pd.DataFrame(result)
    
    def validate(self, df: pd.DataFrame) -> bool:
        """
        验证数据框是否符合标准格式
        
        Args:
            df: 数据框
            
        Returns:
            是否有效
        """
        required_fields = [m.target_field for m in self.schema.field_mappings if m.required]
        return all(field in df.columns for field in required_fields)


def transform_data(df: pd.DataFrame, source_name: str) -> pd.DataFrame:
    """
    便捷函数：转换数据为标准格式
    
    Args:
        df: 原始数据
        source_name: 数据源名称
        
    Returns:
        标准化数据
    """
    schema = get_schema(source_name)
    transformer = DataTransformer(schema)
    return transformer.transform(df)


# ==================== 使用示例 ====================

if __name__ == '__main__':
    print("="*60)
    print("数据源匹配表")
    print("="*60)
    
    print("\n可用数据源:")
    for name in list_schemas():
        schema = get_schema(name)
        print(f"  - {name}: {schema.name}")
    
    print("\n标准字段:")
    for field, desc in STANDARD_FIELDS.items():
        print(f"  - {field}: {desc}")
    
    print("\nTushare字段映射示例:")
    schema = get_schema("tushare_daily")
    for mapping in schema.field_mappings:
        trans = "有转换" if mapping.transform else "无转换"
        req = "必需" if mapping.required else "可选"
        print(f"  {mapping.source_field} -> {mapping.target_field} ({trans}, {req})")
    
    print("\n" + "="*60)
    print("数据源匹配表加载完成")
    print("="*60)
