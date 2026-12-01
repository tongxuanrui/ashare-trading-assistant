# -*- coding: utf-8 -*-
"""
动态止盈止损管理器

支持多种止盈止损策略：
1. 固定比例止盈止损
2. 追踪止盈（回撤）
3. ATR止盈止损
4. 时间止损
5. 波动率调整
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import pandas as pd
import numpy as np
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass


@dataclass
class StopLevel:
    """止盈止损水平"""
    level_type: str      # 'fixed', 'trailing', 'atr', 'time'
    price: float         # 触发价格
    triggered: bool = False
    trigger_time: Optional[str] = None


class DynamicStopManager:
    """动态止盈止损管理器"""
    
    def __init__(self, config):
        self.config = config
        
        # 每个品种的止盈止损设置
        self.stop_levels: Dict[str, Dict] = {}
        
        # 最高价追踪（用于回撤止盈）
        self.peak_prices: Dict[str, float] = {}
        self.trough_prices: Dict[str, float] = {}
        
        # 入场时间（用于时间止损）
        self.entry_times: Dict[str, str] = {}
        
        # ATR缓存
        self.atr_values: Dict[str, float] = {}
    
    def set_position(self, ts_code: str, entry_price: float, entry_time: str,
                    atr: float = 0.0, position_type: str = 'long'):
        """
        设置新持仓的止盈止损
        
        Args:
            ts_code: 股票代码
            entry_price: 入场价格
            entry_time: 入场时间
            atr: 平均真实波幅
            position_type: 'long' / 'short'
        """
        self.stop_levels[ts_code] = {}
        self.peak_prices[ts_code] = entry_price
        self.trough_prices[ts_code] = entry_price
        self.entry_times[ts_code] = entry_time
        self.atr_values[ts_code] = atr
        
        # 1. 固定止损
        if position_type == 'long':
            sl_price = entry_price * (1 + self.config.stop_loss_pct)
        else:
            sl_price = entry_price * (1 - self.config.stop_loss_pct)
        
        self.stop_levels[ts_code]['fixed_stop_loss'] = StopLevel(
            level_type='fixed', price=sl_price
        )
        
        # 2. 固定止盈
        if position_type == 'long':
            tp_price = entry_price * (1 + self.config.stop_profit_pct)
        else:
            tp_price = entry_price * (1 - self.config.stop_profit_pct)
        
        self.stop_levels[ts_code]['fixed_take_profit'] = StopLevel(
            level_type='fixed', price=tp_price
        )
        
        # 3. ATR止盈止损（如果启用）
        if self.config.enable_dynamic_stop and atr > 0:
            if position_type == 'long':
                atr_sl = entry_price - atr * self.config.atr_multiplier_sl
                atr_tp = entry_price + atr * self.config.atr_multiplier_tp
            else:
                atr_sl = entry_price + atr * self.config.atr_multiplier_sl
                atr_tp = entry_price - atr * self.config.atr_multiplier_tp
            
            self.stop_levels[ts_code]['atr_stop_loss'] = StopLevel(
                level_type='atr', price=atr_sl
            )
            self.stop_levels[ts_code]['atr_take_profit'] = StopLevel(
                level_type='atr', price=atr_tp
            )
        
        # 4. 追踪止盈初始化
        self.stop_levels[ts_code]['trailing_stop'] = StopLevel(
            level_type='trailing', price=0.0  # 等待激活
        )
    
    def update_price(self, ts_code: str, current_price: float, current_time: str):
        """
        更新价格，检查止盈止损
        
        Returns:
            Tuple[str, float]: (触发类型, 触发价格) 或 ('', 0)
        """
        if ts_code not in self.stop_levels:
            return '', 0.0
        
        # 更新最高/最低价
        if current_price > self.peak_prices.get(ts_code, 0):
            self.peak_prices[ts_code] = current_price
        if current_price < self.trough_prices.get(ts_code, float('inf')):
            self.trough_prices[ts_code] = current_price
        
        # 检查止损
        stop_triggered, stop_price = self._check_stop_loss(ts_code, current_price, current_time)
        if stop_triggered:
            return 'stop_loss', stop_price
        
        # 检查止盈
        profit_triggered, profit_price = self._check_take_profit(ts_code, current_price, current_time)
        if profit_triggered:
            return 'take_profit', profit_price
        
        # 检查时间止损
        if self.config.time_stop_minutes > 0:
            time_triggered = self._check_time_stop(ts_code, current_time)
            if time_triggered:
                return 'time_stop', current_price
        
        return '', 0.0
    
    def _check_stop_loss(self, ts_code: str, current_price: float, current_time: str) -> Tuple[bool, float]:
        """检查止损"""
        levels = self.stop_levels.get(ts_code, {})
        
        # 检查固定止损
        if 'fixed_stop_loss' in levels:
            sl = levels['fixed_stop_loss']
            if current_price <= sl.price and not sl.triggered:
                sl.triggered = True
                sl.trigger_time = current_time
                return True, sl.price
        
        # 检查ATR止损
        if self.config.enable_dynamic_stop and 'atr_stop_loss' in levels:
            sl = levels['atr_stop_loss']
            if current_price <= sl.price and not sl.triggered:
                sl.triggered = True
                sl.trigger_time = current_time
                return True, sl.price
        
        return False, 0.0
    
    def _check_take_profit(self, ts_code: str, current_price: float, current_time: str) -> Tuple[bool, float]:
        """检查止盈"""
        levels = self.stop_levels.get(ts_code, {})
        
        # 检查固定止盈
        if 'fixed_take_profit' in levels:
            tp = levels['fixed_take_profit']
            if current_price >= tp.price and not tp.triggered:
                # 激活追踪止盈
                self._activate_trailing_stop(ts_code, current_price)
                tp.triggered = True
                tp.trigger_time = current_time
                return True, tp.price
        
        # 检查ATR止盈
        if self.config.enable_dynamic_stop and 'atr_take_profit' in levels:
            tp = levels['atr_take_profit']
            if current_price >= tp.price and not tp.triggered:
                self._activate_trailing_stop(ts_code, current_price)
                tp.triggered = True
                tp.trigger_time = current_time
                return True, tp.price
        
        # 检查追踪止盈
        if 'trailing_stop' in levels:
            ts = levels['trailing_stop']
            if ts.price > 0 and current_price <= ts.price and not ts.triggered:
                ts.triggered = True
                ts.trigger_time = current_time
                return True, ts.price
            
            # 更新追踪止盈价格
            self._update_trailing_stop(ts_code, current_price)
        
        return False, 0.0
    
    def _activate_trailing_stop(self, ts_code: str, current_price: float):
        """激活追踪止盈"""
        if 'trailing_stop' in self.stop_levels[ts_code]:
            # 初始追踪价格 = 当前价 * (1 - 回撤比例)
            trail_price = current_price * (1 - self.config.trailing_stop_pct)
            self.stop_levels[ts_code]['trailing_stop'].price = trail_price
    
    def _update_trailing_stop(self, ts_code: str, current_price: float):
        """更新追踪止盈价格"""
        if 'trailing_stop' not in self.stop_levels[ts_code]:
            return
        
        ts = self.stop_levels[ts_code]['trailing_stop']
        if ts.price <= 0:
            return
        
        # 如果创了新高，提高追踪止盈
        new_trail_price = current_price * (1 - self.config.trailing_stop_pct)
        if new_trail_price > ts.price:
            ts.price = new_trail_price
    
    def _check_time_stop(self, ts_code: str, current_time: str) -> bool:
        """检查时间止损"""
        if ts_code not in self.entry_times:
            return False
        
        entry = datetime.strptime(self.entry_times[ts_code], '%H%M')
        current = datetime.strptime(current_time, '%H%M')
        
        elapsed_minutes = (current - entry).total_seconds() / 60
        
        return elapsed_minutes >= self.config.time_stop_minutes
    
    def remove_position(self, ts_code: str):
        """移除持仓的止盈止损设置"""
        self.stop_levels.pop(ts_code, None)
        self.peak_prices.pop(ts_code, None)
        self.trough_prices.pop(ts_code, None)
        self.entry_times.pop(ts_code, None)
        self.atr_values.pop(ts_code, None)
    
    def get_stop_info(self, ts_code: str) -> Dict:
        """获取止盈止损信息"""
        if ts_code not in self.stop_levels:
            return {}
        
        info = {}
        for name, level in self.stop_levels[ts_code].items():
            info[name] = {
                'price': level.price,
                'triggered': level.triggered
            }
        
        info['peak_price'] = self.peak_prices.get(ts_code, 0)
        info['trough_price'] = self.trough_prices.get(ts_code, 0)
        info['atr'] = self.atr_values.get(ts_code, 0)
        
        return info
    
    def clear_all(self):
        """清空所有设置"""
        self.stop_levels.clear()
        self.peak_prices.clear()
        self.trough_prices.clear()
        self.entry_times.clear()
        self.atr_values.clear()
