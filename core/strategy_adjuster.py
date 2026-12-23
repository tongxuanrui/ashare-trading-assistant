"""
策略权重动态调整系统

根据市场状态动态调整各选股策略的权重
实现"顺势而为"——在正确的时间用正确的策略
"""
import logging
from numbers import Real
from typing import Dict, List, Optional
from dataclasses import dataclass
from datetime import datetime

from core.market_state import MarketStateDetector, get_detector

logger = logging.getLogger(__name__)


@dataclass
class Strategy:
    """策略定义"""
    name: str
    base_weight: float  # 基础权重
    description: str
    suitable_states: List[str]  # 适合的市场状态
    unsuitable_states: List[str]  # 不适合的市场状态


class StrategyWeightAdjuster:
    """策略权重调整器"""
    
    def __init__(self):
        self.detector = get_detector()
        
        # 定义所有策略
        self.strategies = {
            'breakout_volume': Strategy(
                name='放量突破',
                base_weight=1.0,
                description='涨3-7%+放量>5日均量2倍+站上20日线',
                suitable_states=['trend_up', 'euphoria'],
                unsuitable_states=['trend_down', 'panic', 'reversal']
            ),
            'ma_bullish': Strategy(
                name='均线多头',
                base_weight=1.0,
                description='MA5>MA10>MA20>MA60+股价在MA5上方',
                suitable_states=['trend_up'],
                unsuitable_states=['trend_down', 'panic', 'consolidation']
            ),
            'mean_reversion': Strategy(
                name='超跌反弹',
                base_weight=0.8,
                description='近10日跌>15%+RSI<30+企稳信号',
                suitable_states=['trend_down', 'panic', 'consolidation'],
                unsuitable_states=['trend_up', 'euphoria']
            ),
            'sector_momentum': Strategy(
                name='板块动量',
                base_weight=1.0,
                description='热点板块领涨股+资金流入',
                suitable_states=['trend_up', 'euphoria'],
                unsuitable_states=['trend_down', 'panic']
            ),
            'main_force_accum': Strategy(
                name='主力吸筹',
                base_weight=0.9,
                description='主力净流入>5000万+连续3日流入',
                suitable_states=['consolidation', 'trend_up'],
                unsuitable_states=['panic', 'euphoria']
            ),
            'north_bound': Strategy(
                name='北向青睐',
                base_weight=0.8,
                description='外资增持+净流入',
                suitable_states=['trend_up', 'consolidation'],
                unsuitable_states=['panic']
            ),
            'margin_increase': Strategy(
                name='融资加仓',
                base_weight=0.8,
                description='融资余额增加+主力流入',
                suitable_states=['trend_up', 'euphoria'],
                unsuitable_states=['trend_down', 'panic']
            ),
            'sector_resonance': Strategy(
                name='板块共振',
                base_weight=1.0,
                description='板块大涨+个股突破',
                suitable_states=['trend_up'],
                unsuitable_states=['trend_down', 'consolidation']
            ),
            'limit_up_spread': Strategy(
                name='连板扩散',
                base_weight=0.7,
                description='连板股板块+同板块低位股',
                suitable_states=['euphoria', 'trend_up'],
                unsuitable_states=['trend_down', 'panic', 'reversal']
            ),
            'sector_best': Strategy(
                name='板块优选',
                base_weight=0.9,
                description='热点板块内选最优标的',
                suitable_states=['trend_up', 'consolidation'],
                unsuitable_states=['panic']
            ),
        }
    
    def adjust_weights(self, market_state: str, confidence: float) -> Dict[str, float]:
        """
        根据市场状态调整策略权重
        
        Args:
            market_state: 市场状态代码
            confidence: 盘面规则评分
        
        Returns:
            {策略名: 调整后权重}
        """
        state_weights = self.detector.get_strategy_weights(market_state)
        if not state_weights:
            return {}
        if isinstance(confidence, bool) or not isinstance(confidence, Real) or not 0 <= confidence <= 1:
            raise ValueError("market rule score must be a number in [0, 1]")
        confidence_mult = 0.7 + 0.3 * confidence
        adjusted = {}
        
        for key, strategy in self.strategies.items():
            # 基础权重
            base = strategy.base_weight
            
            # 市场状态调整
            state_mult = state_weights.get(key, 1.0)
            
            # 适合度调整
            if market_state in strategy.suitable_states:
                fit_mult = 1.2
            elif market_state in strategy.unsuitable_states:
                fit_mult = 0.5
            else:
                fit_mult = 1.0
            
            # 规则评分越低，所有策略越保守。先乘 0.7 到 1 的系数，再限制单项范围。
            adjusted_weight = base * state_mult * fit_mult * confidence_mult
            
            # 限制范围
            adjusted_weight = max(0.1, min(1.5, adjusted_weight))
            
            adjusted[key] = round(adjusted_weight, 2)
        
        logger.info(f"策略权重调整完成，市场状态: {market_state}")
        return adjusted
    
    def get_active_strategies(self, adjusted_weights: Dict[str, float], 
                              threshold: float = 0.5) -> List[str]:
        """
        获取当前有效的策略列表（权重大于阈值）
        
        Args:
            adjusted_weights: 调整后的权重
            threshold: 激活阈值
        
        Returns:
            有效策略名称列表
        """
        active = []
        for key, weight in sorted(adjusted_weights.items(), key=lambda x: -x[1]):
            if weight >= threshold:
                active.append(f"{self.strategies[key].name}({weight:.2f})")
        return active
    
    def format_adjustment_report(self, market_state: str, confidence: float,
                                  adjusted_weights: Dict[str, float]) -> str:
        """格式化权重调整报告"""
        if market_state == "unknown":
            return "🎯 策略权重调整：行情不足，无法计算"
        state_name = self.detector.STATES.get(market_state, market_state)
        active = self.get_active_strategies(adjusted_weights)
        
        report = f"""
━━━━━━━━━━━━━━━━━━━━━
🎯 策略权重动态调整
━━━━━━━━━━━━━━━━━━━━━
市场状态: {state_name} (规则评分: {confidence:.2f} / 1)

【权重调整详情】
"""
        for key, weight in sorted(adjusted_weights.items(), key=lambda x: -x[1]):
            strategy = self.strategies[key]
            base = strategy.base_weight
            change = f"+{(weight/base-1)*100:.0f}%" if weight > base else f"{(weight/base-1)*100:.0f}%"
            status = "✅" if weight >= 0.7 else "⚠️" if weight >= 0.5 else "❌"
            report += f"  {status} {strategy.name}: {weight:.2f} ({change})\n"
        
        report += f"\n【当前有效策略】\n"
        if active:
            for s in active[:5]:  # 只显示前5个
                report += f"  • {s}\n"
        else:
            report += "  ⚠️ 无有效策略，建议观望\n"
        
        # 操作建议
        report += f"\n【操作建议】\n"
        if market_state in ['panic', 'trend_down']:
            report += "  • 控制仓位，优先防守\n"
            report += "  • 关注超跌反弹机会\n"
        elif market_state in ['euphoria']:
            report += "  • 可积极参与，但避免追高\n"
            report += "  • 设置移动止盈\n"
        elif market_state in ['trend_up']:
            report += "  • 顺势而为，持股为主\n"
            report += "  • 回调加仓\n"
        elif market_state in ['reversal']:
            report += "  • 观望为主，等待方向明确\n"
            report += "  • 减少操作频率\n"
        else:
            report += "  • 震荡市，高抛低吸\n"
            report += "  • 控制单笔仓位\n"
        
        report += "━━━━━━━━━━━━━━━━━━━━━"
        return report


# 全局调整器实例
_adjuster = None

def get_adjuster() -> StrategyWeightAdjuster:
    """获取全局调整器实例"""
    global _adjuster
    if _adjuster is None:
        _adjuster = StrategyWeightAdjuster()
    return _adjuster


def adjust_strategy_weights(market_state: str, confidence: float) -> Dict[str, float]:
    """
    便捷函数：调整策略权重
    
    Args:
        market_state: 市场状态
        confidence: 盘面规则评分
    
    Returns:
        调整后权重字典
    """
    adjuster = get_adjuster()
    return adjuster.adjust_weights(market_state, confidence)


def get_strategy_adjustment_report(market_data: Optional[Dict] = None) -> str:
    """
    获取策略调整报告（用于盘前简报）
    
    Args:
        market_data: 市场数据（可选，不传则自动获取）
    
    Returns:
        格式化报告
    """
    try:
        detector = get_detector()
        adjuster = get_adjuster()
        
        # 获取市场数据
        if market_data is None:
            from core.unified_data_source import get_data_source
            data_source = get_data_source()
            market_data = data_source.get_market_overview()
        
        # 检测市场状态
        state, confidence, details = detector.detect(market_data)
        
        # 调整权重
        adjusted = adjuster.adjust_weights(state, confidence)
        
        # 生成报告
        return adjuster.format_adjustment_report(state, confidence, adjusted)
        
    except Exception as e:
        logger.error(f"生成策略调整报告失败: {e}")
        return "🎯 策略权重调整：数据获取失败，无法计算"
