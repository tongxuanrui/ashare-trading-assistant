"""
市场状态 + 策略调整 整合模块

提供便捷的统一接口，用于：
1. 盘前简报中显示市场状态
2. 选股时动态调整策略权重
3. 生成操作建议
"""
import logging
from typing import Dict, Tuple, Optional
from datetime import datetime

from core.market_state import detect_market_state, get_detector
from core.strategy_adjuster import adjust_strategy_weights, get_adjuster

logger = logging.getLogger(__name__)


class MarketAdaptiveSystem:
    """
    市场自适应系统
    
    整合市场状态判断 + 策略权重调整
    提供一站式市场分析和策略建议
    """
    
    def __init__(self):
        self.detector = get_detector()
        self.adjuster = get_adjuster()
        self._last_state = None
        self._last_confidence = 0
        self._last_adjusted_weights = {}
        self._last_update = None
    
    def analyze(self, market_data: Optional[Dict] = None, 
                force_refresh: bool = False) -> Dict:
        """
        执行完整的市场分析
        
        Args:
            market_data: 市场数据（可选，不传则自动获取）
            force_refresh: 强制刷新（忽略缓存）
        
        Returns:
            完整分析结果
        """
        # 检查缓存（5分钟内不重复计算）
        if not force_refresh and self._last_update:
            elapsed = (datetime.now() - self._last_update).total_seconds()
            if elapsed < 300 and self._last_state:
                logger.debug(f"使用缓存的市场状态（{elapsed:.0f}秒前）")
                return self._get_cached_result()
        
        try:
            # 获取市场数据
            if market_data is None:
                market_data = self._fetch_market_data()
            
            # 1. 判断市场状态
            state, confidence, details = self.detector.detect(market_data)
            
            # 2. 调整策略权重
            adjusted_weights = self.adjuster.adjust_weights(state, confidence)
            
            # 3. 生成操作建议
            suggestions = self._generate_suggestions(state, adjusted_weights)
            
            # 缓存结果
            self._last_state = state
            self._last_confidence = confidence
            self._last_adjusted_weights = adjusted_weights
            self._last_update = datetime.now()
            
            result = {
                'market_state': state,
                'state_name': self.detector.STATES.get(state, state),
                'confidence': confidence,
                'scores': details.get('scores', {}),
                'adjusted_weights': adjusted_weights,
                'active_strategies': self.adjuster.get_active_strategies(adjusted_weights),
                'suggestions': suggestions,
                'timestamp': self._last_update.isoformat()
            }
            
            logger.info(f"市场自适应分析完成: {result['state_name']} (置信度: {confidence:.1%})")
            return result
            
        except Exception as e:
            logger.error(f"市场自适应分析失败: {e}")
            return self._get_fallback_result()
    
    def _fetch_market_data(self) -> Dict:
        """获取市场数据"""
        try:
            from core.unified_data_source import get_data_source
            data_source = get_data_source()
            return data_source.get_market_overview()
        except Exception as e:
            logger.error(f"获取市场数据失败: {e}")
            # 返回默认数据
            return {
                'index_sh': {'change_pct': 0},
                'index_sz': {'change_pct': 0},
                'index_cy': {'change_pct': 0},
                'market_breadth': {'up': 2500, 'down': 2500, 'limit_up': 30, 'limit_down': 10},
                'volatility': 1.0,
                'volume_trend': 'normal'
            }
    
    def _generate_suggestions(self, state: str, weights: Dict) -> Dict:
        """生成操作建议"""
        suggestions = {
            'position': 'medium',  # light/medium/heavy
            'action': 'watch',     # buy/sell/watch/hold
            'style': 'balanced',   # aggressive/balanced/conservative
            'notes': []
        }
        
        if state == 'panic':
            suggestions['position'] = 'light'
            suggestions['action'] = 'watch'
            suggestions['style'] = 'conservative'
            suggestions['notes'] = [
                '⚠️ 市场恐慌，控制仓位',
                '👀 关注超跌反弹机会（超跌反弹策略权重提升）',
                '❌ 避免追涨，避免重仓'
            ]
        
        elif state == 'trend_down':
            suggestions['position'] = 'light'
            suggestions['action'] = 'watch'
            suggestions['style'] = 'conservative'
            suggestions['notes'] = [
                '⚠️ 下跌趋势，防守为主',
                '👀 等待企稳信号',
                '❌ 放量突破可能是假突破（权重降低）'
            ]
        
        elif state == 'consolidation':
            suggestions['position'] = 'medium'
            suggestions['action'] = 'watch'
            suggestions['style'] = 'balanced'
            suggestions['notes'] = [
                '🔄 震荡市，高抛低吸',
                '⚠️ 均线多头信号可能失真（权重降低）',
                '👀 关注超跌反弹和主力吸筹'
            ]
        
        elif state == 'reversal':
            suggestions['position'] = 'light'
            suggestions['action'] = 'watch'
            suggestions['style'] = 'conservative'
            suggestions['notes'] = [
                '⚠️ 变盘节点，方向不明',
                '⏸️ 建议观望，减少操作',
                '👀 等待趋势确认'
            ]
        
        elif state == 'trend_up':
            suggestions['position'] = 'medium'
            suggestions['action'] = 'buy'
            suggestions['style'] = 'balanced'
            suggestions['notes'] = [
                '✅ 顺势而为，持股为主',
                '📈 放量突破、均线多头策略有效',
                '💡 回调是加仓机会'
            ]
        
        elif state == 'euphoria':
            suggestions['position'] = 'medium'
            suggestions['action'] = 'hold'
            suggestions['style'] = 'aggressive'
            suggestions['notes'] = [
                '🔥 市场情绪狂热',
                '✅ 可参与但避免追高',
                '⚠️ 设置移动止盈，随时准备撤退'
            ]
        
        else:
            suggestions['notes'] = ['⚠️ 市场状态不明，谨慎操作']
        
        return suggestions
    
    def _get_cached_result(self) -> Dict:
        """获取缓存的结果"""
        return {
            'market_state': self._last_state,
            'state_name': self.detector.STATES.get(self._last_state, self._last_state),
            'confidence': self._last_confidence,
            'adjusted_weights': self._last_adjusted_weights,
            'active_strategies': self.adjuster.get_active_strategies(self._last_adjusted_weights),
            'cached': True,
            'timestamp': self._last_update.isoformat()
        }
    
    def _get_fallback_result(self) -> Dict:
        """获取默认回退结果"""
        return {
            'market_state': 'unknown',
            'state_name': '状态不明',
            'confidence': 0,
            'adjusted_weights': {k: v.base_weight for k, v in self.adjuster.strategies.items()},
            'active_strategies': [],
            'suggestions': {
                'position': 'light',
                'action': 'watch',
                'style': 'conservative',
                'notes': ['⚠️ 数据获取失败，默认保守策略']
            },
            'timestamp': datetime.now().isoformat()
        }
    
    def format_premarket_report(self) -> str:
        """生成盘前简报格式报告"""
        result = self.analyze()
        
        report = f"""
━━━━━━━━━━━━━━━━━━━━━
🎯 市场状态与策略调整
━━━━━━━━━━━━━━━━━━━━━

【市场状态】{result['state_name']}
置信度: {result['confidence']:.1%}

【今日策略权重】
"""
        # 显示前5个权重最高的策略
        weights = result['adjusted_weights']
        for key, weight in sorted(weights.items(), key=lambda x: -x[1])[:5]:
            strategy = self.adjuster.strategies[key]
            status = "✅" if weight >= 0.8 else "⚠️" if weight >= 0.5 else "❌"
            report += f"{status} {strategy.name}: {weight:.2f}\n"
        
        # 操作建议
        suggestions = result['suggestions']
        report += f"\n【操作建议】\n"
        for note in suggestions['notes']:
            report += f"{note}\n"
        
        report += "━━━━━━━━━━━━━━━━━━━━━"
        return report


# 全局系统实例
_adaptive_system = None

def get_adaptive_system() -> MarketAdaptiveSystem:
    """获取全局自适应系统实例"""
    global _adaptive_system
    if _adaptive_system is None:
        _adaptive_system = MarketAdaptiveSystem()
    return _adaptive_system


# 便捷函数
def analyze_market(market_data: Optional[Dict] = None) -> Dict:
    """分析市场（便捷函数）"""
    system = get_adaptive_system()
    return system.analyze(market_data)


def get_premarket_adaptive_report() -> str:
    """获取盘前自适应报告（便捷函数）"""
    system = get_adaptive_system()
    return system.format_premarket_report()
