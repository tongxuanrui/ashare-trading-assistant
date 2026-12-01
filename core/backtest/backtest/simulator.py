"""
模拟交易模块

职责：
1. 模拟买卖成交
2. 计算手续费、滑点
3. 管理持仓和资金
4. 记录交易历史
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import numpy as np
from datetime import datetime
from typing import Dict, List, Optional
from dataclasses import dataclass, field


@dataclass
class Position:
    """持仓信息"""
    ts_code: str
    name: str = ''
    shares: int = 0          # 股数
    avg_cost: float = 0.0    # 成本价
    current_price: float = 0.0  # 当前价
    market_value: float = 0.0   # 市值
    buy_date: str = ''       # 买入日期
    
    @property
    def pnl(self) -> float:
        """浮盈浮亏"""
        return (self.current_price - self.avg_cost) * self.shares
    
    @property
    def pnl_pct(self) -> float:
        """浮盈浮亏率"""
        if self.avg_cost == 0:
            return 0.0
        return (self.current_price - self.avg_cost) / self.avg_cost


@dataclass
class Trade:
    """交易记录"""
    trade_date: str
    ts_code: str
    name: str
    action: str  # 'buy' / 'sell'
    shares: int
    price: float
    amount: float  # 成交金额
    commission: float  # 手续费
    slippage: float    # 滑点损失
    pnl: float = 0.0   # 平仓盈亏（卖出时）


class TradeSimulator:
    """交易模拟器"""
    
    def __init__(self, config):
        self.config = config
        self.cash: float = config.initial_capital
        self.positions: Dict[str, Position] = {}  # ts_code -> Position
        self.trades: List[Trade] = []
        self.positions_history: List[Dict] = []
        
    @property
    def position_value(self) -> float:
        """持仓市值"""
        return sum(p.market_value for p in self.positions.values())
    
    @property
    def total_value(self) -> float:
        """总资产"""
        return self.cash + self.position_value
    
    def get_nav(self) -> float:
        """获取当前净值（相对于初始资金）"""
        return self.total_value / self.config.initial_capital
    
    def reset(self):
        """重置状态"""
        self.cash = self.config.initial_capital
        self.positions = {}
        self.trades = []
        self.positions_history = []
    
    def execute_signals(self, trade_date: str, signals: List[Dict], daily_df: pd.DataFrame):
        """
        执行交易信号
        
        Args:
            signals: 信号列表，每个信号包含 {'ts_code': '', 'action': 'buy'/'sell', 'weight': 1.0}
        """
        if not signals:
            return
            
        # 按优先级执行：先卖后买
        sell_signals = [s for s in signals if s.get('action') == 'sell']
        buy_signals = [s for s in signals if s.get('action') == 'buy']
        
        # 执行卖出
        for signal in sell_signals:
            self._sell(trade_date, signal, daily_df)
            
        # 执行买入
        for signal in buy_signals:
            self._buy(trade_date, signal, daily_df)
    
    def _buy(self, trade_date: str, signal: Dict, daily_df: pd.DataFrame):
        """执行买入"""
        ts_code = signal['ts_code']
        
        # 检查是否已持有
        if ts_code in self.positions:
            return
            
        # 检查持仓数量限制
        if len(self.positions) >= self.config.max_positions:
            return
            
        # 获取当日行情
        row = daily_df[daily_df['ts_code'] == ts_code]
        if row.empty:
            return
            
        close_price = float(row.iloc[0]['close'])
        
        # 计算买入数量（按配置的仓位大小）
        position_value = self.total_value * self.config.position_size
        max_shares = int(position_value / close_price / 100) * 100  # 取100的整数倍
        
        if max_shares < 100:
            return
            
        # 计算成本（含滑点）
        exec_price = close_price * (1 + self.config.slippage)
        amount = max_shares * exec_price
        commission = amount * self.config.commission_rate
        total_cost = amount + commission
        
        # 检查资金
        if total_cost > self.cash:
            # 资金不足，减少数量
            max_shares = int(self.cash / (exec_price * (1 + self.config.commission_rate)) / 100) * 100
            if max_shares < 100:
                return
            amount = max_shares * exec_price
            commission = amount * self.config.commission_rate
            total_cost = amount + commission
        
        # 执行买入
        self.cash -= total_cost
        
        name = row.iloc[0].get('name', ts_code)
        self.positions[ts_code] = Position(
            ts_code=ts_code,
            name=name,
            shares=max_shares,
            avg_cost=exec_price,
            current_price=close_price,
            market_value=max_shares * close_price,
            buy_date=trade_date
        )
        
        # 记录交易
        self.trades.append(Trade(
            trade_date=trade_date,
            ts_code=ts_code,
            name=name,
            action='buy',
            shares=max_shares,
            price=exec_price,
            amount=amount,
            commission=commission,
            slippage=exec_price - close_price
        ))
    
    def _sell(self, trade_date: str, signal: Dict, daily_df: pd.DataFrame):
        """执行卖出"""
        ts_code = signal['ts_code']
        
        # 检查是否持有
        if ts_code not in self.positions:
            return
            
        position = self.positions[ts_code]
        
        # 获取当日行情
        row = daily_df[daily_df['ts_code'] == ts_code]
        if row.empty:
            return
            
        close_price = float(row.iloc[0]['close'])
        
        # 计算成交（含滑点）
        exec_price = close_price * (1 - self.config.slippage)
        amount = position.shares * exec_price
        commission = amount * self.config.commission_rate
        net_amount = amount - commission
        
        # 计算盈亏
        pnl = (exec_price - position.avg_cost) * position.shares - commission
        
        # 执行卖出
        self.cash += net_amount
        del self.positions[ts_code]
        
        # 记录交易
        self.trades.append(Trade(
            trade_date=trade_date,
            ts_code=ts_code,
            name=position.name,
            action='sell',
            shares=position.shares,
            price=exec_price,
            amount=amount,
            commission=commission,
            slippage=close_price - exec_price,
            pnl=pnl
        ))
    
    def update_positions(self, trade_date: str, daily_df: pd.DataFrame):
        """更新持仓市值"""
        for ts_code, position in list(self.positions.items()):
            row = daily_df[daily_df['ts_code'] == ts_code]
            if not row.empty:
                close_price = float(row.iloc[0]['close'])
                position.current_price = close_price
                position.market_value = position.shares * close_price
        
        # 记录持仓历史
        self.positions_history.append({
            'trade_date': trade_date,
            'positions': {k: {
                'shares': v.shares,
                'avg_cost': v.avg_cost,
                'current_price': v.current_price,
                'market_value': v.market_value,
                'pnl': v.pnl,
                'pnl_pct': v.pnl_pct
            } for k, v in self.positions.items()},
            'cash': self.cash,
            'position_value': self.position_value,
            'total_value': self.total_value
        })
