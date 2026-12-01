# -*- coding: utf-8 -*-
"""
短线回测配置
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class IntradayConfig:
    """短线高频回测配置"""
    
    # 基础配置
    start_date: str = '20240101'
    end_date: str = ''  # 空表示至今
    initial_capital: float = 1000000.0  # 初始资金100万
    
    # 交易模式
    trade_mode: str = 't1'  # 't0' (T+0: ETF/可转债) / 't1' (T+1: A股普通股票)
    tradable_types: List[str] = field(default_factory=lambda: ['STOCK'])  # A股主板/创业板/科创板
    
    # 时间配置
    trade_start_time: str = '0930'  # 开盘时间
    trade_end_time: str = '1500'    # 收盘时间
    close_positions_before_end: bool = True  # 收盘前平仓
    close_before_end_minutes: int = 5  # 收盘前5分钟平仓
    
    # 资金管理
    max_positions: int = 5           # 同时最多持有多少只
    max_position_value: float = 0.2  # 单个品种最大占比 20%
    max_daily_trades: int = 20       # 每日最多交易次数
    
    # 止盈止损
    stop_loss_pct: float = -0.02      # 固定止损 -2%
    stop_profit_pct: float = 0.05     # 固定止盈 +5%
    trailing_stop_pct: float = 0.03   # 回撤止盈 3%
    time_stop_minutes: int = 30       # 时间止损：持仑30分钟无盈利平仓
    
    # 动态止盈止损
    enable_dynamic_stop: bool = True
    atr_multiplier_sl: float = 1.5    # ATR止损倍数
    atr_multiplier_tp: float = 3.0    # ATR止盈倍数
    volatility_adjust: bool = True    # 根据波动率调整止盈止损
    
    # 滑点模型
    slippage_model: str = 'volatility'  # 'fixed' / 'volatility' / 'liquidity'
    base_slippage: float = 0.0005       # 基础滑点 0.05%
    volatility_factor: float = 0.5      # 波动率因子
    
    # 手续费
    commission_rate: float = 0.0003     # 万分之3
    min_commission: float = 5.0         # 最低手续费5元
    stamp_duty: float = 0.001           # 印花税千分之1（卖出时）
    transfer_fee: float = 0.00002       # 过户费十万分之2
    
    # 选股过滤
    min_amount: float = 1000000         # 最小成交额100万
    max_spread_pct: float = 0.02        # 最大润润率2%
    min_volatility: float = 0.005       # 最小波动率0.5%
    
    # 参数优化
    optimize_params: bool = False       # 是否优化参数
    param_grid: Dict = field(default_factory=dict)  # 参数搜索网格
    
    def to_dict(self) -> dict:
        """转换为字典"""
        return {
            'start_date': self.start_date,
            'end_date': self.end_date,
            'initial_capital': self.initial_capital,
            'trade_mode': self.trade_mode,
            'tradable_types': self.tradable_types,
            'stop_loss_pct': self.stop_loss_pct,
            'stop_profit_pct': self.stop_profit_pct,
            'trailing_stop_pct': self.trailing_stop_pct,
            'commission_rate': self.commission_rate,
        }


# 预设配置
PRESET_CONFIGS = {
    'aggressive': IntradayConfig(
        # 激进型：高领等、紧止损
        max_positions=3,
        stop_loss_pct=-0.015,
        stop_profit_pct=0.08,
        trailing_stop_pct=0.04,
        max_position_value=0.25,
        time_stop_minutes=20,
    ),
    'conservative': IntradayConfig(
        # 保守型：分散、宽止损
        max_positions=8,
        stop_loss_pct=-0.03,
        stop_profit_pct=0.03,
        trailing_stop_pct=0.02,
        max_position_value=0.12,
        time_stop_minutes=45,
    ),
    'etf_t0': IntradayConfig(
        # ETF做T+0
        trade_mode='t0',
        tradable_types=['ETF'],
        max_positions=5,
        stop_loss_pct=-0.01,
        stop_profit_pct=0.03,
        close_positions_before_end=True,
        close_before_end_minutes=3,
    ),
    'kzz_t0': IntradayConfig(
        # 可转债做T+0
        trade_mode='t0',
        tradable_types=['KZZ'],
        max_positions=3,
        stop_loss_pct=-0.008,
        stop_profit_pct=0.02,
        close_positions_before_end=True,
        close_before_end_minutes=2,
    ),
}
