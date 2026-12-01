# -*- coding: utf-8 -*-
"""
Level-2 行情数据模块
提供逐笔成交、逐笔委托的实时监控和分析
"""

from .client import Level2Client
from .parser import DataParser
from .monitor import BigOrderMonitor, FundFlowMonitor
from .storage import DataStorage
from .alerts import AlertManager
from .stock_validator import (
    Level2StockValidator,
    L2ValidationResult,
    L2ValidationStatus,
    enhance_stock_picks_with_l2,
    format_l2_enhanced_picks
)

__version__ = '1.0.0'
__all__ = [
    'Level2Client',
    'DataParser', 
    'BigOrderMonitor',
    'FundFlowMonitor',
    'DataStorage',
    'AlertManager',
    'Level2StockValidator',
    'L2ValidationResult',
    'L2ValidationStatus',
    'enhance_stock_picks_with_l2',
    'format_l2_enhanced_picks',
]
