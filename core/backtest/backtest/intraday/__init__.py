"""
短线高频回测系统

特性：
- 分钟级数据回测
- T+0模式（ETF/可转债）
- 动态止盈止损
- 精细滑点模型
- 参数动态优化
"""

from .intraday_config import IntradayConfig, PRESET_CONFIGS
from .intraday_engine import IntradayBacktestEngine, IntradayResult, quick_intraday_backtest
from .t0_simulator import T0Simulator, IntradayPosition, IntradayTrade
from .slippage_model import SlippageModel, AdaptiveSlippage
from .dynamic_stop import DynamicStopManager, StopLevel
from .parameter_optimizer import ParameterOptimizer, OptimizationResult, OPTIMIZATION_PRESETS

__all__ = [
    # 配置
    'IntradayConfig', 'PRESET_CONFIGS',
    # 引擎
    'IntradayBacktestEngine', 'IntradayResult', 'quick_intraday_backtest',
    # 模拟器
    'T0Simulator', 'IntradayPosition', 'IntradayTrade',
    # 滑点
    'SlippageModel', 'AdaptiveSlippage',
    # 止盈止损
    'DynamicStopManager', 'StopLevel',
    # 优化
    'ParameterOptimizer', 'OptimizationResult', 'OPTIMIZATION_PRESETS',
]
