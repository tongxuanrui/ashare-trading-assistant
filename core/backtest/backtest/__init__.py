"""
OpenClaw 回测系统
基于现有选股策略的历史验证框架

支持两种模式：
1. 日线级回测 - 选股+波段策略
2. 分钟级回测 - 短线高频T+0策略
"""

# 日线回测（原有）
from .backtest_engine import BacktestEngine, BacktestConfig
from .strategy_adapter import StrategyAdapter
from .simulator import TradeSimulator
from .metrics import PerformanceMetrics

# 分钟级回测（新增）
from .intraday import (
    IntradayBacktestEngine, IntradayConfig,
    T0Simulator, IntradayPosition,
    SlippageModel, DynamicStopManager,
    ParameterOptimizer
)

__all__ = [
    # 日线回测
    'BacktestEngine', 'BacktestConfig', 'StrategyAdapter', 
    'TradeSimulator', 'PerformanceMetrics',
    # 分钟级回测
    'IntradayBacktestEngine', 'IntradayConfig',
    'T0Simulator', 'IntradayPosition',
    'SlippageModel', 'DynamicStopManager',
    'ParameterOptimizer',
]
