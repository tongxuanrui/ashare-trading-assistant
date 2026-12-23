"""
市场状态判断系统

基于多维度指标判断当前市场状态：
- 趋势市（上涨/下跌）
- 震荡市
- 变盘市
- 恐慌市
- 狂热市

输出：市场状态 + 规则评分 + 建议策略权重调整
"""
import logging
import math
from numbers import Integral, Real
from typing import Dict, Tuple, Optional
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


def _validate_snapshot(data: Dict) -> None:
    """Require each input actually used to classify the market."""
    if not isinstance(data, dict) or not isinstance(data.get("index_sh"), dict):
        raise ValueError("market.index_sh.change_pct is required")
    for field, value in (("index_sh.change_pct", data["index_sh"].get("change_pct")),
                         ("volatility", data.get("volatility"))):
        if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
            raise ValueError(f"market.{field} must be a finite number")
    if data["volatility"] < 0:
        raise ValueError("market.volatility must be non-negative")
    breadth = data.get("market_breadth")
    if not isinstance(breadth, dict):
        raise ValueError("market.market_breadth is required")
    for field in ("up", "down", "limit_up", "limit_down"):
        count = breadth.get(field)
        if isinstance(count, bool) or not isinstance(count, Integral) or count < 0:
            raise ValueError(f"market_breadth.{field} must be a non-negative integer")
    if not (breadth["up"] or breadth["down"]):
        raise ValueError("market_breadth needs at least one advancing or declining stock")
    if breadth["limit_up"] > breadth["up"] or breadth["limit_down"] > breadth["down"]:
        raise ValueError("market_breadth limit counts exceed the corresponding up/down counts")


class MarketStateDetector:
    """市场状态检测器"""
    
    # 市场状态定义
    STATES = {
        'trend_up': '上涨趋势',
        'trend_down': '下跌趋势',
        'consolidation': '震荡整理',
        'reversal': '变盘节点',
        'panic': '恐慌下跌',
        'euphoria': '狂热上涨',
        'unknown': '状态不明'
    }
    
    def __init__(self):
        self.state_weights = {
            'trend_up': {
                'breakout_volume': 1.2,      # 放量突破权重+20%
                'ma_bullish': 1.2,           # 均线多头权重+20%
                'mean_reversion': 0.6,       # 超跌反弹权重-40%
                'sector_momentum': 1.3,      # 板块动量权重+30%
            },
            'trend_down': {
                'breakout_volume': 0.5,      # 放量突破权重-50%（假突破多）
                'ma_bullish': 0.4,           # 均线多头权重-60%
                'mean_reversion': 1.3,       # 超跌反弹权重+30%
                'sector_momentum': 0.6,      # 板块动量权重-40%
            },
            'consolidation': {
                'breakout_volume': 1.0,      # 正常
                'ma_bullish': 0.7,           # 均线多头权重-30%（假信号多）
                'mean_reversion': 1.2,       # 超跌反弹权重+20%
                'sector_momentum': 0.8,      # 板块动量权重-20%
            },
            'reversal': {
                'breakout_volume': 0.6,      # 观望
                'ma_bullish': 0.6,           # 观望
                'mean_reversion': 0.8,       # 谨慎
                'sector_momentum': 0.7,      # 观望
            },
            'panic': {
                'breakout_volume': 0.3,      # 几乎不用
                'ma_bullish': 0.3,           # 几乎不用
                'mean_reversion': 1.5,       # 逆向布局权重+50%
                'sector_momentum': 0.5,      # 减少
            },
            'euphoria': {
                'breakout_volume': 0.8,      # 谨慎追涨
                'ma_bullish': 0.9,           # 正常偏谨慎
                'mean_reversion': 0.4,       # 减少（可能继续涨）
                'sector_momentum': 1.0,      # 正常
            }
        }
    
    def detect(self, market_data: Dict) -> Tuple[str, float, Dict]:
        """
        检测当前市场状态
        
        Args:
            market_data: 市场数据字典
                {
                    'index_sh': {'close': 3380, 'change_pct': -1.0, ...},
                    'index_sz': {'close': 10800, 'change_pct': -1.5, ...},
                    'index_cy': {'close': 2150, 'change_pct': -2.0, ...},
                    'market_breadth': {'up': 800, 'down': 4200, 'limit_up': 20, 'limit_down': 150},
                    'volatility': 1.5,  # 波动率
                    'ma_trend': 'down',  # 均线趋势
                    'volume_trend': 'shrink',  # 量能趋势
                }
        
        Returns:
            (state, confidence, details)
            state: 状态代码
            confidence: 规则评分 0-1，无法分类时用 0 占位
            details: 详细判断依据
        """
        try:
            _validate_snapshot(market_data)
            scores = self._calculate_scores(market_data)
            state, confidence = self._determine_state(scores)
            
            details = {
                'scores': scores,
                'weights': self.state_weights.get(state, {}),
                'timestamp': datetime.now().isoformat()
            }
            
            logger.info(f"市场状态判断: {self.STATES.get(state, state)} (规则评分: {confidence:.2f})")
            return state, confidence, details
            
        except Exception as e:
            logger.error(f"市场状态判断失败: {e}")
            return 'unknown', 0.0, {'error': str(e)}
    
    def _calculate_scores(self, data: Dict) -> Dict:
        """计算各项评分"""
        scores = {
            'trend_strength': 0,      # 趋势强度
            'volatility': 0,          # 波动率得分
            'breadth': 0,             # 广度得分
            'sentiment': 0,           # 情绪得分
            'volume': 0,              # 量能得分
        }
        
        # 1. 趋势强度评分
        if 'index_sh' in data:
            sh_change = data['index_sh'].get('change_pct', 0)
            if sh_change > 1.5:
                scores['trend_strength'] = 2    # 强上涨
            elif sh_change > 0.5:
                scores['trend_strength'] = 1    # 弱上涨
            elif sh_change > -0.5:
                scores['trend_strength'] = 0    # 震荡
            elif sh_change > -1.5:
                scores['trend_strength'] = -1   # 弱下跌
            else:
                scores['trend_strength'] = -2   # 强下跌
        
        # 2. 波动率评分
        volatility = data.get('volatility', 1.0)
        if volatility > 2.0:
            scores['volatility'] = 2    # 高波动
        elif volatility > 1.2:
            scores['volatility'] = 1    # 中高波动
        elif volatility > 0.8:
            scores['volatility'] = 0    # 正常
        else:
            scores['volatility'] = -1   # 低波动
        
        # 3. 市场广度评分
        if 'market_breadth' in data:
            breadth = data['market_breadth']
            up = breadth.get('up', 0)
            down = breadth.get('down', 0)
            limit_up = breadth.get('limit_up', 0)
            limit_down = breadth.get('limit_down', 0)
            
            total = up + down
            if total > 0:
                up_ratio = up / total
                if up_ratio > 0.7:
                    scores['breadth'] = 2       # 普涨
                elif up_ratio > 0.55:
                    scores['breadth'] = 1       # 涨多跌少
                elif up_ratio > 0.45:
                    scores['breadth'] = 0       # 均衡
                elif up_ratio > 0.3:
                    scores['breadth'] = -1      # 跌多涨少
                else:
                    scores['breadth'] = -2      # 普跌
            
            # 涨跌停家数
            if limit_down > 50 and limit_up < 20:
                scores['sentiment'] = -2        # 恐慌
            elif limit_up > 100 and limit_down < 10:
                scores['sentiment'] = 2         # 狂热
            elif limit_up > 50:
                scores['sentiment'] = 1         # 积极
            elif limit_down > 30:
                scores['sentiment'] = -1        # 低迷
        
        # 4. 量能评分
        volume_trend = data.get('volume_trend', 'normal')
        if volume_trend == 'expand':
            scores['volume'] = 1
        elif volume_trend == 'shrink':
            scores['volume'] = -1
        
        return scores
    
    def _determine_state(self, scores: Dict) -> Tuple[str, float]:
        """根据评分确定市场状态"""
        trend = scores['trend_strength']
        volatility = scores['volatility']
        breadth = scores['breadth']
        sentiment = scores['sentiment']
        volume = scores['volume']
        
        # 恐慌判断：大跌 + 普跌 + 恐慌情绪
        if trend <= -2 and breadth <= -2 and sentiment <= -1:
            confidence = min(0.9, (abs(trend) + abs(breadth) + abs(sentiment)) / 6)
            return 'panic', confidence
        
        # 狂热判断：大涨 + 普涨 + 狂热情绪
        if trend >= 2 and breadth >= 2 and sentiment >= 2:
            confidence = min(0.9, (trend + breadth + sentiment) / 6)
            return 'euphoria', confidence
        
        # 变盘判断：高波动 + 趋势不明
        if volatility >= 2 and abs(trend) <= 1:
            confidence = min(0.8, (volatility + 1) / 3)
            return 'reversal', confidence
        
        # 上涨趋势
        if trend >= 1 and breadth >= 0:
            confidence = min(0.85, (trend + breadth + 2) / 5)
            return 'trend_up', confidence
        
        # 下跌趋势
        if trend <= -1 and breadth <= 0:
            confidence = min(0.85, (abs(trend) + abs(breadth) + 2) / 5)
            return 'trend_down', confidence
        
        # 震荡整理（默认）
        confidence = 0.6
        if abs(trend) <= 0.5 and abs(breadth) <= 0.5:
            confidence = 0.75
        return 'consolidation', confidence
    
    def get_strategy_weights(self, state: str) -> Dict:
        """获取指定状态下的策略权重调整"""
        if state == 'unknown':
            return {}
        return self.state_weights.get(state, {
            'breakout_volume': 1.0,
            'ma_bullish': 1.0,
            'mean_reversion': 1.0,
            'sector_momentum': 1.0,
        })
    
    def format_report(self, state: str, confidence: float, details: Dict) -> str:
        """格式化市场状态报告"""
        if state == 'unknown':
            return "📊 市场状态判断：行情不足，无法分类或计算策略权重"
        state_name = self.STATES.get(state, state)
        weights = self.get_strategy_weights(state)
        
        report = f"""
━━━━━━━━━━━━━━━━━━━━━
📊 市场状态判断
━━━━━━━━━━━━━━━━━━━━━
当前状态: {state_name}
规则评分: {confidence:.2f} / 1

【判断依据】
"""
        scores = details.get('scores', {})
        for key, value in scores.items():
            report += f"  {key}: {value:+d}\n"
        
        report += "\n【策略权重调整】\n"
        for strategy, weight in weights.items():
            change = f"+{(weight-1)*100:.0f}%" if weight > 1 else f"{(weight-1)*100:.0f}%"
            report += f"  {strategy}: {weight:.1f}x ({change})\n"
        
        report += "━━━━━━━━━━━━━━━━━━━━━"
        return report


# 全局检测器实例
_detector = None

def get_detector() -> MarketStateDetector:
    """获取全局检测器实例"""
    global _detector
    if _detector is None:
        _detector = MarketStateDetector()
    return _detector


def detect_market_state(market_data: Dict) -> Tuple[str, float, Dict]:
    """
    便捷函数：检测市场状态
    
    Args:
        market_data: 市场数据
    
    Returns:
        (state, confidence, details)
    """
    detector = get_detector()
    return detector.detect(market_data)


def get_current_state_report() -> str:
    """
    获取当前市场状态报告（用于盘前简报）
    """
    try:
        # 从数据源获取市场数据
        from core.unified_data_source import get_data_source
        
        data_source = get_data_source()
        market_data = data_source.get_market_overview()
        
        detector = get_detector()
        state, confidence, details = detector.detect(market_data)
        
        return detector.format_report(state, confidence, details)
        
    except Exception as e:
        logger.error(f"生成市场状态报告失败: {e}")
        return "📊 市场状态判断：数据获取失败，无法分类"
