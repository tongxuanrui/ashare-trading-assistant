"""
情绪驱动的选股策略增强
将情绪分析整合到选股策略中
"""
import logging
from typing import Dict, List, Any, Optional
from datetime import datetime

from core.emotion_integrator import get_emotion_integrator, get_current_market_emotion

logger = logging.getLogger(__name__)


class EmotionEnhancedSelector:
    """情绪增强选股器"""
    
    def __init__(self):
        self.emotion_integrator = get_emotion_integrator()
    
    def adjust_strategy_weights(self, base_weights: Dict[str, float]) -> Dict[str, float]:
        """
        根据市场情绪调整策略权重
        
        Args:
            base_weights: 基础策略权重
            
        Returns:
            调整后的权重
        """
        emotion_data = get_current_market_emotion()
        emotion_score = emotion_data.get('market_emotion', 50)
        extreme_signal = emotion_data.get('extreme_signal')
        
        adjusted_weights = base_weights.copy()
        
        # 根据情绪调整各策略权重
        if extreme_signal == 'panic' or emotion_score < 30:
            # 极度恐慌：超跌反弹、主力吸筹策略加分
            adjusted_weights['oversold_bounce'] = base_weights.get('oversold_bounce', 1.0) * 1.5
            adjusted_weights['main_accumulation'] = base_weights.get('main_accumulation', 1.0) * 1.3
            adjusted_weights['breakout'] = base_weights.get('breakout', 1.0) * 0.5  # 突破策略减分
            logger.info(f"市场情绪恐慌({emotion_score})，优先超跌反弹策略")
            
        elif extreme_signal == 'greed' or emotion_score > 70:
            # 极度贪婪：趋势策略、板块龙头加分
            adjusted_weights['breakout'] = base_weights.get('breakout', 1.0) * 1.3
            adjusted_weights['sector_leader'] = base_weights.get('sector_leader', 1.0) * 1.4
            adjusted_weights['oversold_bounce'] = base_weights.get('oversold_bounce', 1.0) * 0.6
            logger.info(f"市场情绪贪婪({emotion_score})，优先趋势突破策略")
            
        else:
            # 中性情绪：正常权重
            logger.info(f"市场情绪中性({emotion_score})，使用标准策略权重")
        
        return adjusted_weights
    
    def score_stock_with_emotion(self, stock_data: Dict, 
                                  base_score: float) -> Dict[str, Any]:
        """
        结合情绪分析给股票打分
        
        Args:
            stock_data: 股票数据 {'symbol': '000001', 'name': '平安银行', ...}
            base_score: 基础评分
            
        Returns:
            增强后的评分结果
        """
        symbol = stock_data.get('symbol')
        
        # 获取个股情绪
        stock_emotion = self.emotion_integrator.get_stock_emotion(symbol, hours=24)
        
        # 获取市场情绪
        market_emotion = get_current_market_emotion()
        
        emotion_adjustment = 0
        emotion_reason = []
        
        if stock_emotion:
            stock_emotion_score = stock_emotion.get('emotion_score', 50)
            
            # 个股情绪与市场情绪对比
            market_score = market_emotion.get('market_emotion', 50)
            emotion_diff = stock_emotion_score - market_score
            
            if emotion_diff > 15:
                # 个股情绪明显强于市场（逆势走强）
                emotion_adjustment += 1.0
                emotion_reason.append(f"个股情绪强于市场(+{emotion_diff})")
            elif emotion_diff < -15:
                # 个股情绪明显弱于市场
                emotion_adjustment -= 0.5
                emotion_reason.append(f"个股情绪弱于市场({emotion_diff})")
            
            # 高置信度情绪加分
            if stock_emotion.get('confidence', 0) > 0.8 and stock_emotion_score > 60:
                emotion_adjustment += 0.5
                emotion_reason.append("高置信度乐观情绪")
        
        # 极端市场情绪调整
        if market_emotion.get('extreme_signal') == 'panic':
            # 恐慌时，基础分高的股票（抗跌）额外加分
            if base_score > 6:
                emotion_adjustment += 0.5
                emotion_reason.append("恐慌市中表现抗跌")
        
        final_score = min(base_score + emotion_adjustment, 10)
        
        return {
            'symbol': symbol,
            'name': stock_data.get('name'),
            'base_score': base_score,
            'emotion_adjustment': emotion_adjustment,
            'final_score': final_score,
            'stock_emotion': stock_emotion.get('emotion_label') if stock_emotion else None,
            'market_emotion': market_emotion.get('emotion_label'),
            'reason': emotion_reason,
            'updated_at': datetime.now().isoformat()
        }
    
    def filter_by_emotion(self, stock_list: List[Dict], 
                          min_emotion_score: int = None) -> List[Dict]:
        """
        根据情绪过滤股票列表
        
        Args:
            stock_list: 股票列表
            min_emotion_score: 最低情绪分数要求
            
        Returns:
            过滤后的列表
        """
        if min_emotion_score is None:
            # 根据市场情绪动态调整
            market_emotion = get_current_market_emotion()
            if market_emotion.get('extreme_signal') == 'panic':
                min_emotion_score = 40  # 恐慌时放宽要求
            else:
                min_emotion_score = 50
        
        filtered = []
        for stock in stock_list:
            symbol = stock.get('symbol')
            emotion = self.emotion_integrator.get_stock_emotion(symbol, hours=24)
            
            if emotion and emotion.get('emotion_score', 0) >= min_emotion_score:
                stock['emotion_score'] = emotion.get('emotion_score')
                stock['emotion_label'] = emotion.get('emotion_label')
                filtered.append(stock)
            elif not emotion:
                # 没有情绪数据，保留
                filtered.append(stock)
        
        return filtered
    
    def get_emotion_trading_advice(self) -> Dict[str, Any]:
        """
        获取基于情绪的交易建议
        
        Returns:
            {
                'market_emotion': 45,
                'emotion_label': '中性偏空',
                'advice': '谨慎操作，控制仓位',
                'suggested_strategies': ['oversold_bounce', 'main_accumulation'],
                'avoid_strategies': ['breakout', 'sector_leader'],
                'position_suggestion': '50%',
                'risk_level': 'medium'
            }
        """
        emotion_data = get_current_market_emotion()
        score = emotion_data.get('market_emotion', 50)
        extreme = emotion_data.get('extreme_signal')
        trend = emotion_data.get('emotion_trend')
        
        advice = {
            'market_emotion': score,
            'emotion_label': emotion_data.get('emotion_label'),
            'emotion_trend': trend,
            'extreme_signal': extreme
        }
        
        if extreme == 'panic' or score < 25:
            advice.update({
                'advice': '市场极度恐慌，可能是底部区域，可逐步建仓',
                'suggested_strategies': ['oversold_bounce', 'main_accumulation', 'mean_reversion'],
                'avoid_strategies': ['breakout', 'momentum'],
                'position_suggestion': '60-70%',
                'risk_level': 'high_opportunity'
            })
        elif score < 40:
            advice.update({
                'advice': '市场情绪偏悲观，谨慎操作，等待企稳信号',
                'suggested_strategies': ['oversold_bounce', 'value'],
                'avoid_strategies': ['breakout'],
                'position_suggestion': '40-50%',
                'risk_level': 'medium_high'
            })
        elif score > 80 or extreme == 'greed':
            advice.update({
                'advice': '市场极度贪婪，注意风险，适当减仓',
                'suggested_strategies': ['trend_following', 'sector_leader'],
                'avoid_strategies': ['oversold_bounce', 'bottom_fishing'],
                'position_suggestion': '30-40%',
                'risk_level': 'high_risk'
            })
        elif score > 65:
            advice.update({
                'advice': '市场情绪乐观，可积极参与趋势行情',
                'suggested_strategies': ['breakout', 'sector_leader', 'momentum'],
                'avoid_strategies': ['oversold_bounce'],
                'position_suggestion': '70-80%',
                'risk_level': 'medium'
            })
        else:
            advice.update({
                'advice': '市场情绪中性，正常操作，精选个股',
                'suggested_strategies': ['breakout', 'main_accumulation', 'value'],
                'avoid_strategies': [],
                'position_suggestion': '50-60%',
                'risk_level': 'medium'
            })
        
        return advice


# 便捷函数
def get_emotion_selector() -> EmotionEnhancedSelector:
    """获取情绪增强选股器"""
    return EmotionEnhancedSelector()


def get_emotion_trading_advice() -> Dict[str, Any]:
    """获取情绪交易建议"""
    selector = get_emotion_selector()
    return selector.get_emotion_trading_advice()