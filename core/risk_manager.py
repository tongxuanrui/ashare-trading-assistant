"""
风险管理模块 - Risk Manager
基于 portfolio-risk-manager + risk-management-specialist
立即实施，不等节后
"""
from typing import Dict, Literal
from enum import Enum
from numbers import Real

class RiskLevel(Enum):
    """风险等级"""
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    UNACCEPTABLE = "Unacceptable"

class PositionSizing:
    """仓位管理常量"""
    MAX_SINGLE_POSITION = 0.12  # 单票最大12%
    STARTER_POSITION = 0.03     # 起步3%
    ADD_ON_STEP = 0.02          # 加仓2%/次
    CASH_BUFFER = 0.05          # 现金缓冲5%

class RiskManager:
    """
    风险管理器
    
    每笔交易必须经过：
    1. 风险评估
    2. 仓位计算
    3. 触发/失效条件设定
    """
    
    def assess_trade_risk(self, probability: float, severity: float) -> RiskLevel:
        """
        评估交易风险等级
        
        Args:
            probability: 成功概率 (0-1)
            severity: 失败严重性 (0-1，损失比例)
        
        Returns:
            RiskLevel
        """
        for field, value in (("probability", probability), ("severity", severity)):
            if isinstance(value, bool) or not isinstance(value, Real) or not 0 <= value <= 1:
                raise ValueError(f"risk.{field} must be a number between 0 and 1")
        # 风险矩阵简化版
        if probability >= 0.7 and severity <= 0.05:
            return RiskLevel.LOW
        elif probability >= 0.5 and severity <= 0.08:
            return RiskLevel.MEDIUM
        elif probability >= 0.3 and severity <= 0.10:
            return RiskLevel.HIGH
        else:
            return RiskLevel.UNACCEPTABLE
    
    def calculate_position_size(self, confidence: Literal['high', 'medium', 'low'], 
                               portfolio_value: float) -> Dict:
        """
        计算仓位大小
        
        Args:
            confidence: 置信度
            portfolio_value: 组合总值
        
        Returns:
            仓位建议
        """
        if confidence == 'high':
            starter = PositionSizing.MAX_SINGLE_POSITION
        elif confidence == 'medium':
            starter = PositionSizing.STARTER_POSITION + PositionSizing.ADD_ON_STEP
        else:  # low
            starter = PositionSizing.STARTER_POSITION
        
        max_position = PositionSizing.MAX_SINGLE_POSITION
        
        return {
            'starter_pct': starter,
            'starter_amount': portfolio_value * starter,
            'max_pct': max_position,
            'max_amount': portfolio_value * max_position,
            'add_on_step': PositionSizing.ADD_ON_STEP
        }
    
    def set_trade_conditions(self, entry_price: float, stop_loss: float) -> Dict:
        """
        设定交易条件
        
        Args:
            entry_price: 入场价
            stop_loss: 止损价
        
        Returns:
            完整交易计划
        """
        return {
            'trigger_add': {
                'condition': f'价格突破{entry_price}',
                'action': '买入起步仓位'
            },
            'trigger_reduce': {
                'condition': f'浮盈+5%({entry_price * 1.05:.2f})或+8%({entry_price * 1.08:.2f})',
                'action': '分步减仓'
            },
            'invalidation': {
                'condition': f'价格跌破{stop_loss}（止损{(stop_loss/entry_price-1)*100:.1f}%）',
                'action': '无条件止损'
            },
            'confidence': 'medium'  # 默认中等置信度
        }
    
    def generate_trade_plan(self, stock_code: str, stock_name: str,
                           entry_price: float, stop_loss: float,
                           portfolio_value: float,
                           confidence: Literal['high', 'medium', 'low'] = 'medium') -> Dict:
        """
        生成完整交易计划
        
        Args:
            stock_code: 股票代码
            stock_name: 股票名称
            entry_price: 入场价
            stop_loss: 止损价
            portfolio_value: 组合总值
            confidence: 置信度
        
        Returns:
            完整交易计划
        """
        # 计算仓位
        position = self.calculate_position_size(confidence, portfolio_value)
        
        # 设定交易条件
        conditions = self.set_trade_conditions(entry_price, stop_loss)
        
        # 风险评估
        # 简化：假设成功率与置信度相关
        prob = {'high': 0.7, 'medium': 0.5, 'low': 0.3}[confidence]
        severity = (entry_price - stop_loss) / entry_price
        risk_level = self.assess_trade_risk(prob, severity)
        
        return {
            'stock_code': stock_code,
            'stock_name': stock_name,
            'entry_price': entry_price,
            'stop_loss': stop_loss,
            'position': position,
            'conditions': conditions,
            'risk_assessment': {
                'probability': prob,
                'severity': severity,
                'risk_level': risk_level.value,
                'acceptable': risk_level != RiskLevel.UNACCEPTABLE
            },
            'confidence': confidence
        }

# 全局实例
risk_manager = RiskManager()

# 便捷函数
def assess_trade(probability: float, severity: float) -> RiskLevel:
    """快速评估风险"""
    return risk_manager.assess_trade_risk(probability, severity)

def calculate_position(confidence: str, portfolio_value: float) -> Dict:
    """快速计算仓位"""
    return risk_manager.calculate_position_size(confidence, portfolio_value)

def generate_plan(stock_code: str, stock_name: str,
                 entry_price: float, stop_loss: float,
                 portfolio_value: float, confidence: str = 'medium') -> Dict:
    """快速生成交易计划"""
    return risk_manager.generate_trade_plan(stock_code, stock_name,
                                           entry_price, stop_loss,
                                           portfolio_value, confidence)


if __name__ == '__main__':
    # 测试
    print('风险管理模块测试')
    print('=' * 60)
    
    # 测试风险评估
    risk = assess_trade(0.6, 0.05)
    print(f'风险评估: {risk.value}')
    
    # 测试仓位计算
    pos = calculate_position('medium', 100000)
    print(f'仓位建议: 起步{pos["starter_pct"]*100:.0f}%, 最大{pos["max_pct"]*100:.0f}%')
    
    # 测试交易计划
    plan = generate_plan('002261', '拓维信息', 35.50, 34.50, 100000, 'medium')
    print(f'交易计划: {plan["stock_name"]} 止损{plan["stop_loss"]}')
    print(f'风险等级: {plan["risk_assessment"]["risk_level"]}')
