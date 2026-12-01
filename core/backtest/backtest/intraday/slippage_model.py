# -*- coding: utf-8 -*-
"""
滑点模型

基于以下因素计算实际成交滑点：
1. 固定滑点
2. 波动率调整滑点
3. 流动性调整滑点
"""

import numpy as np
from typing import Optional


class SlippageModel:
    """滑点模型"""
    
    def __init__(self, config):
        self.config = config
        self.model_type = config.slippage_model
        self.base_slippage = config.base_slippage
        self.volatility_factor = config.volatility_factor
    
    def get_slippage(self, action: str, price: float, 
                     volatility: float = 0.0, volume: float = 0.0,
                     bid_ask_spread: float = 0.0) -> float:
        """
        计算滑点
        
        Args:
            action: 'buy' or 'sell'
            price: 目标价格
            volatility: 波动率（小数表示）
            volume: 成交量
            bid_ask_spread: 买卖价差
            
        Returns:
            float: 滑点百分比（买入为正，卖出为负）
        """
        if self.model_type == 'fixed':
            return self._fixed_slippage(action)
        elif self.model_type == 'volatility':
            return self._volatility_slippage(action, volatility)
        elif self.model_type == 'liquidity':
            return self._liquidity_slippage(action, volatility, volume, bid_ask_spread)
        else:
            return self._fixed_slippage(action)
    
    def _fixed_slippage(self, action: str) -> float:
        """固定滑点"""
        return self.base_slippage if action == 'buy' else -self.base_slippage
    
    def _volatility_slippage(self, action: str, volatility: float) -> float:
        """
        基于波动率的滑点
        
        波动率越高，滑点越大
        """
        # 波动率调整系数
        vol_adjust = 1 + volatility * self.volatility_factor * 10
        slippage = self.base_slippage * vol_adjust
        
        # 限制最大滑点
        slippage = min(slippage, 0.002)  # 最大0.2%
        
        return slippage if action == 'buy' else -slippage
    
    def _liquidity_slippage(self, action: str, volatility: float, 
                           volume: float, bid_ask_spread: float) -> float:
        """
        基于流动性的滑点
        
        考虑：
        - 波动率
        - 成交量（流动性）
        - 买卖价差
        """
        # 基础滑点
        slippage = self.base_slippage
        
        # 波动率调整
        vol_adjust = 1 + volatility * self.volatility_factor * 10
        slippage *= vol_adjust
        
        # 流动性调整（成交量越低，滑点越大）
        if volume > 0:
            # 假设1000万是标准成交额
            liquidity_factor = max(0.5, min(2.0, 10000000 / volume))
            slippage *= liquidity_factor
        
        # 买卖价差调整
        if bid_ask_spread > 0:
            # 买卖价差的一半作为额外滑点
            spread_slippage = bid_ask_spread / 2
            slippage += spread_slippage
        
        # 限制最大滑点
        slippage = min(slippage, 0.005)  # 最大0.5%
        
        return slippage if action == 'buy' else -slippage
    
    def estimate_impact(self, order_value: float, avg_daily_volume: float) -> float:
        """
        估计市场冲击成本
        
        基于订单金额占日均成交额的比例
        """
        if avg_daily_volume <= 0:
            return 0.001  # 默认0.1%
        
        # 简化的市场冲击模型
        participation_rate = order_value / avg_daily_volume
        impact = 0.0001 * np.sqrt(participation_rate * 100)  # 根号模型
        
        return min(impact, 0.01)  # 最大1%


class AdaptiveSlippage:
    """自适应滑点模型（根据历史交易学习）"""
    
    def __init__(self):
        self.slippage_history = []
        self.avg_slippage = 0.0005  # 初始估计
    
    def record_actual_slippage(self, expected_price: float, actual_price: float, action: str):
        """记录实际滑点"""
        slippage = abs(actual_price - expected_price) / expected_price
        self.slippage_history.append(slippage)
        
        # 更新平均滑点（移动平均）
        if len(self.slippage_history) > 100:
            self.slippage_history = self.slippage_history[-100:]
        self.avg_slippage = np.mean(self.slippage_history)
    
    def get_predicted_slippage(self) -> float:
        """获取预测滑点"""
        # 加一个安全边际
        return self.avg_slippage * 1.2
