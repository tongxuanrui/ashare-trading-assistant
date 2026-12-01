"""
市场状态判断系统测试
"""
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from core.market_state import MarketStateDetector, detect_market_state
from core.strategy_adjuster import StrategyWeightAdjuster, adjust_strategy_weights
from core.market_adaptive import MarketAdaptiveSystem, analyze_market


class TestMarketStateDetector:
    """测试市场状态检测器"""
    
    def test_detector_initialization(self):
        """测试检测器初始化"""
        detector = MarketStateDetector()
        assert detector is not None
        assert 'trend_up' in detector.STATES
        assert 'panic' in detector.STATES
    
    def test_trend_up_detection(self):
        """测试上涨趋势判断"""
        detector = MarketStateDetector()
        
        market_data = {
            'index_sh': {'change_pct': 2.0},
            'index_sz': {'change_pct': 2.5},
            'market_breadth': {'up': 4000, 'down': 1000, 'limit_up': 80, 'limit_down': 5},
            'volatility': 1.2,
            'volume_trend': 'expand'
        }
        
        state, confidence, details = detector.detect(market_data)
        assert state == 'trend_up'
        assert confidence > 0.5
        assert 'scores' in details
    
    def test_panic_detection(self):
        """测试恐慌下跌判断"""
        detector = MarketStateDetector()
        
        market_data = {
            'index_sh': {'change_pct': -3.0},
            'index_sz': {'change_pct': -3.5},
            'market_breadth': {'up': 500, 'down': 4500, 'limit_up': 10, 'limit_down': 80},
            'volatility': 2.5,
            'volume_trend': 'expand'
        }
        
        state, confidence, details = detector.detect(market_data)
        assert state == 'panic'
        assert confidence > 0.5
    
    def test_consolidation_detection(self):
        """测试震荡整理判断"""
        detector = MarketStateDetector()
        
        market_data = {
            'index_sh': {'change_pct': 0.2},
            'index_sz': {'change_pct': -0.1},
            'market_breadth': {'up': 2600, 'down': 2400, 'limit_up': 40, 'limit_down': 20},
            'volatility': 0.8,
            'volume_trend': 'normal'
        }
        
        state, confidence, details = detector.detect(market_data)
        assert state == 'consolidation'
    
    def test_get_strategy_weights(self):
        """测试获取策略权重"""
        detector = MarketStateDetector()
        
        weights = detector.get_strategy_weights('trend_up')
        assert 'breakout_volume' in weights
        assert weights['breakout_volume'] > 1.0  # 上涨趋势中放量突破权重增加
        
        weights = detector.get_strategy_weights('panic')
        assert weights['mean_reversion'] > 1.0  # 恐慌中超跌反弹权重增加
    
    def test_format_report(self):
        """测试报告格式化"""
        detector = MarketStateDetector()
        
        report = detector.format_report('trend_up', 0.8, {'scores': {}})
        assert '上涨趋势' in report
        assert '策略权重调整' in report


class TestStrategyWeightAdjuster:
    """测试策略权重调整器"""
    
    def test_adjuster_initialization(self):
        """测试调整器初始化"""
        adjuster = StrategyWeightAdjuster()
        assert adjuster is not None
        assert len(adjuster.strategies) == 10
    
    def test_weight_adjustment_trend_up(self):
        """测试上涨趋势权重调整"""
        adjuster = StrategyWeightAdjuster()
        
        weights = adjuster.adjust_weights('trend_up', 0.8)
        
        # 上涨趋势中，放量突破和均线多头权重应增加
        assert weights['breakout_volume'] > 1.0
        assert weights['ma_bullish'] > 1.0
        # 超跌反弹权重应降低
        assert weights['mean_reversion'] < 1.0
    
    def test_weight_adjustment_panic(self):
        """测试恐慌下跌权重调整"""
        adjuster = StrategyWeightAdjuster()
        
        weights = adjuster.adjust_weights('panic', 0.8)
        
        # 恐慌中，超跌反弹权重应大幅增加
        assert weights['mean_reversion'] > 1.0
        # 放量突破权重应大幅降低
        assert weights['breakout_volume'] < 0.5
    
    def test_get_active_strategies(self):
        """测试获取有效策略"""
        adjuster = StrategyWeightAdjuster()
        
        weights = {
            'breakout_volume': 1.2,
            'ma_bullish': 0.3,
            'mean_reversion': 0.8
        }
        
        active = adjuster.get_active_strategies(weights, threshold=0.5)
        assert len(active) == 2  # breakout_volume 和 mean_reversion
    
    def test_format_adjustment_report(self):
        """测试调整报告格式化"""
        adjuster = StrategyWeightAdjuster()
        
        weights = adjuster.adjust_weights('trend_up', 0.8)
        report = adjuster.format_adjustment_report('trend_up', 0.8, weights)
        
        assert '上涨趋势' in report
        assert '放量突破' in report
        assert '操作建议' in report


class TestMarketAdaptiveSystem:
    """测试市场自适应系统"""
    
    def test_system_initialization(self):
        """测试系统初始化"""
        system = MarketAdaptiveSystem()
        assert system is not None
    
    def test_analyze_with_mock_data(self):
        """测试使用模拟数据分析"""
        system = MarketAdaptiveSystem()
        
        mock_data = {
            'index_sh': {'change_pct': 2.0},
            'index_sz': {'change_pct': 2.5},
            'index_cy': {'change_pct': 3.0},
            'market_breadth': {'up': 4000, 'down': 1000, 'limit_up': 80, 'limit_down': 5},
            'volatility': 1.2,
            'volume_trend': 'expand'
        }
        
        result = system.analyze(mock_data)
        
        assert 'market_state' in result
        assert 'adjusted_weights' in result
        assert 'suggestions' in result
        assert 'active_strategies' in result
    
    def test_suggestion_generation(self):
        """测试建议生成"""
        system = MarketAdaptiveSystem()
        
        # 测试恐慌状态建议
        suggestions = system._generate_suggestions('panic', {})
        assert suggestions['position'] == 'light'
        assert suggestions['style'] == 'conservative'
        assert len(suggestions['notes']) > 0
        
        # 测试上涨趋势建议
        suggestions = system._generate_suggestions('trend_up', {})
        assert suggestions['action'] == 'buy'
    
    def test_premarket_report_format(self):
        """测试盘前报告格式"""
        system = MarketAdaptiveSystem()
        
        report = system.format_premarket_report()
        assert '市场状态' in report
        assert '策略权重' in report
        assert '操作建议' in report


class TestIntegration:
    """集成测试"""
    
    def test_full_pipeline(self):
        """测试完整流程"""
        # 1. 检测市场状态
        market_data = {
            'index_sh': {'change_pct': -2.5},
            'index_sz': {'change_pct': -3.0},
            'market_breadth': {'up': 400, 'down': 4600, 'limit_up': 5, 'limit_down': 100},
            'volatility': 2.8,
            'volume_trend': 'expand'
        }
        
        state, confidence, details = detect_market_state(market_data)
        assert state == 'panic'
        
        # 2. 调整策略权重
        weights = adjust_strategy_weights(state, confidence)
        assert weights['mean_reversion'] > weights['breakout_volume']
        
        # 3. 完整分析
        result = analyze_market(market_data)
        assert result['market_state'] == 'panic'
        assert 'suggestions' in result
    
    def test_caching(self):
        """测试缓存机制"""
        system = MarketAdaptiveSystem()
        
        # 第一次分析
        result1 = system.analyze()
        
        # 立即第二次分析（应该使用缓存）
        result2 = system.analyze()
        
        # 强制刷新
        result3 = system.analyze(force_refresh=True)
        
        # 缓存的结果应该标记为cached
        if result2.get('cached'):
            assert result2['market_state'] == result1['market_state']


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
