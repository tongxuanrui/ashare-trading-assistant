# -*- coding: utf-8 -*-
"""
T+0 交易模拟器

特性：
- 支持同一品种多次买卖（日内）
- 分批建仓/分批出货
- 实时计算浮盈浮亏
- 精确的手续费计算
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from collections import defaultdict

from .slippage_model import SlippageModel


@dataclass
class IntradayTrade:
    """日内交易记录"""
    trade_time: str           # 交易时间
    ts_code: str
    name: str
    action: str               # 'buy' / 'sell'
    shares: int
    price: float              # 指定价格
    exec_price: float         # 实际成交价
    amount: float             # 成交金额
    commission: float         # 手续费
    slippage: float           # 滑点成本
    stamp_duty: float = 0.0   # 印花税（卖出）
    pnl: float = 0.0          # 实现盈亏


@dataclass
class IntradayPosition:
    """日内持仓（支持T+1冻结）"""
    ts_code: str
    name: str
    trades: List[Dict] = field(default_factory=list)  # 所有交易记录
    buy_date: str = ''       # 买入日期（T+1判断用）
    
    @property
    def total_shares(self) -> int:
        """总股数（包括今日买入和昨日买入）"""
        buy_shares = sum(t['shares'] for t in self.trades if t['action'] == 'buy')
        sell_shares = sum(t['shares'] for t in self.trades if t['action'] == 'sell')
        return buy_shares - sell_shares
    
    def get_sellable_shares(self, current_date: str, trade_mode: str = 't1') -> int:
        """
        获取可卖出股数
        
        T+1模式：只有昨日之前买入的股票才能卖
        T+0模式：所有持仓都可以卖
        """
        if trade_mode == 't0':
            return self.total_shares
        
        # T+1模式：计算昨日之前买入的股票
        sellable = 0
        for trade in self.trades:
            if trade['action'] == 'buy':
                # 如果买入日期早于当前日期，则可卖
                if trade['date'] < current_date:
                    sellable += trade['shares']
            elif trade['action'] == 'sell':
                sellable -= trade['shares']
        
        return max(0, sellable)
    
    @property
    def avg_cost(self) -> float:
        """平均成本"""
        buy_trades = [t for t in self.trades if t['action'] == 'buy']
        if not buy_trades:
            return 0.0
        total_cost = sum(t['shares'] * t['price'] for t in buy_trades)
        total_shares = sum(t['shares'] for t in buy_trades)
        return total_cost / total_shares if total_shares > 0 else 0.0
    
    @property
    def market_value(self, current_price: float = 0.0) -> float:
        """市值"""
        return self.total_shares * current_price
    
    def unrealized_pnl(self, current_price: float) -> float:
        """浮盈浮亏"""
        if self.total_shares <= 0:
            return 0.0
        return (current_price - self.avg_cost) * self.total_shares
    
    def add_trade(self, action: str, shares: int, price: float, trade_time: str, trade_date: str = None):
        """添加交易"""
        if trade_date is None:
            trade_date = trade_time[:8] if len(trade_time) >= 8 else ''
        
        self.trades.append({
            'action': action,
            'shares': shares,
            'price': price,
            'time': trade_time,
            'date': trade_date
        })


class T0Simulator:
    """T+0 交易模拟器"""
    
    def __init__(self, config):
        self.config = config
        self.cash: float = config.initial_capital
        self.positions: Dict[str, IntradayPosition] = {}
        self.trades: List[IntradayTrade] = []
        self.daily_stats: List[Dict] = []
        
        # 实时资产
        self.current_prices: Dict[str, float] = {}
        
        # 滑点模型
        self.slippage_model = SlippageModel(config)
        
        # 今日交易次数
        self.today_trade_count: int = 0
        self.current_date: str = ''
    
    @property
    def position_value(self) -> float:
        """持仓市值"""
        total = 0.0
        for ts_code, pos in self.positions.items():
            if ts_code in self.current_prices:
                total += pos.total_shares * self.current_prices[ts_code]
        return total
    
    @property
    def total_value(self) -> float:
        """总资产"""
        return self.cash + self.position_value
    
    def get_nav(self) -> float:
        """当前净值"""
        return self.total_value / self.config.initial_capital
    
    def reset(self):
        """重置状态"""
        self.cash = self.config.initial_capital
        self.positions = {}
        self.trades = []
        self.daily_stats = []
        self.current_prices = {}
        self.today_trade_count = 0
        self.current_date = ''
    
    def update_date(self, trade_date: str):
        """更新日期"""
        if trade_date != self.current_date:
            # 新的交易日，记录上一日统计
            if self.current_date:
                self._record_daily_stats()
            
            self.current_date = trade_date
            self.today_trade_count = 0
    
    def _record_daily_stats(self):
        """记录日统计"""
        self.daily_stats.append({
            'date': self.current_date,
            'cash': self.cash,
            'position_value': self.position_value,
            'total_value': self.total_value,
            'trade_count': self.today_trade_count,
            'position_count': len(self.positions)
        })
    
    def can_trade(self) -> bool:
        """检查是否可以交易"""
        return self.today_trade_count < self.config.max_daily_trades
    
    def buy(self, ts_code: str, name: str, trade_time: str, 
            price: float, shares: Optional[int] = None,
            volatility: float = 0.0, volume: float = 0.0) -> bool:
        """
        买入
        
        Args:
            ts_code: 股票代码
            name: 股票名称
            trade_time: 交易时间
            price: 目标价格
            shares: 股数（默认按配置计算）
            volatility: 波动率（用于滑点计算）
            volume: 成交量（用于流动性计算）
        """
        if not self.can_trade():
            return False
        
        # 检查持仓数量限制
        if ts_code not in self.positions and len(self.positions) >= self.config.max_positions:
            return False
        
        # 计算滑点
        exec_price = price * (1 + self.slippage_model.get_slippage(
            'buy', price, volatility, volume
        ))
        
        # 计算股数（如果未指定）
        if shares is None:
            max_value = self.total_value * self.config.max_position_value
            shares = int(max_value / exec_price / 100) * 100
        
        if shares < 100:
            return False
        
        # 计算成本
        amount = shares * exec_price
        commission = max(amount * self.config.commission_rate, self.config.min_commission)
        total_cost = amount + commission
        
        # 检查资金
        if total_cost > self.cash:
            # 资金不足，调整数量
            max_shares = int((self.cash - commission) / exec_price / 100) * 100
            if max_shares < 100:
                return False
            shares = max_shares
            amount = shares * exec_price
            commission = max(amount * self.config.commission_rate, self.config.min_commission)
            total_cost = amount + commission
        
        # 执行买入
        self.cash -= total_cost
        
        # 更新持仓
        if ts_code not in self.positions:
            self.positions[ts_code] = IntradayPosition(ts_code, name)
        
        # 记录买入日期（用于T+1判断）
        trade_date = trade_time[:8] if len(trade_time) >= 8 else self.current_date
        
        self.positions[ts_code].add_trade('buy', shares, exec_price, trade_time, trade_date)
        
        # 记录交易
        self.trades.append(IntradayTrade(
            trade_time=trade_time,
            ts_code=ts_code,
            name=name,
            action='buy',
            shares=shares,
            price=price,
            exec_price=exec_price,
            amount=amount,
            commission=commission,
            slippage=exec_price - price
        ))
        
        self.today_trade_count += 1
        return True
    
    def sell(self, ts_code: str, name: str, trade_time: str,
             price: float, shares: Optional[int] = None,
             volatility: float = 0.0, volume: float = 0.0) -> bool:
        """
        卖出
        
        Returns:
            bool: 是否成功
        """
        if ts_code not in self.positions:
            return False
            
        position = self.positions[ts_code]
        
        # T+1检查：只有昨日之前买入的股票才能卖
        current_date = trade_time[:8] if len(trade_time) >= 8 else self.current_date
        sellable_shares = position.get_sellable_shares(current_date, self.config.trade_mode)
        
        if sellable_shares <= 0:
            return False
        
        if not self.can_trade():
            return False
        
        # 计算滑点
        exec_price = price * (1 - self.slippage_model.get_slippage(
            'sell', price, volatility, volume
        ))
        
        # 确定卖出数量
        if shares is None:
            shares = sellable_shares
        elif shares > sellable_shares:
            # T+1模式下，请求卖出超过可卖数量时直接失败
            return False
        
        shares = (shares // 100) * 100  # 取100的整数倍
        if shares <= 0:
            return False
        
        # 计算盈亏
        avg_cost = position.avg_cost
        realized_pnl = (exec_price - avg_cost) * shares
        
        # 计算费用
        amount = shares * exec_price
        commission = max(amount * self.config.commission_rate, self.config.min_commission)
        stamp_duty = amount * self.config.stamp_duty
        total_fee = commission + stamp_duty
        
        # 执行交易
        net_amount = amount - total_fee
        self.cash += net_amount
        
        # 更新持仓
        current_date = trade_time[:8] if len(trade_time) >= 8 else self.current_date
        position.add_trade('sell', shares, exec_price, trade_time, current_date)
        
        # 如果全部卖出，移除持仓
        if position.total_shares <= 0:
            del self.positions[ts_code]
        
        # 记录交易
        self.trades.append(IntradayTrade(
            trade_time=trade_time,
            ts_code=ts_code,
            name=name,
            action='sell',
            shares=shares,
            price=price,
            exec_price=exec_price,
            amount=amount,
            commission=commission,
            slippage=price - exec_price,
            stamp_duty=stamp_duty,
            pnl=realized_pnl
        ))
        
        self.today_trade_count += 1
        return True
    
    def close_all_positions(self, trade_time: str, prices: Dict[str, float]):
        """平仓所有持仓（收盘前）
        
        T+1注意：只能卖出昨日之前买入的股票
        """
        current_date = trade_time[:8] if len(trade_time) >= 8 else self.current_date
        for ts_code, position in list(self.positions.items()):
            if ts_code in prices:
                # 获取可卖出数量
                sellable_shares = position.get_sellable_shares(current_date, self.config.trade_mode)
                if sellable_shares > 0:
                    self.sell(
                        ts_code, position.name, trade_time,
                        prices[ts_code], sellable_shares
                    )
    
    def update_prices(self, prices: Dict[str, float]):
        """更新实时价格"""
        self.current_prices.update(prices)
    
    def get_unrealized_pnl(self) -> float:
        """获取未实现盈亏"""
        total = 0.0
        for ts_code, pos in self.positions.items():
            if ts_code in self.current_prices:
                total += pos.unrealized_pnl(self.current_prices[ts_code])
        return total
    
    def get_realized_pnl(self) -> float:
        """获取已实现盈亏"""
        return sum(t.pnl for t in self.trades if t.action == 'sell')
