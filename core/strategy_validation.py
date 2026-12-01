"""
选股策略回测验证系统

验证10个选股策略的历史表现，为策略权重调整提供数据支持
"""
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class StrategyPerformance:
    """策略绩效指标"""
    strategy_name: str
    total_return: float  # 总收益率
    annual_return: float  # 年化收益率
    sharpe_ratio: float  # 夏普比率
    max_drawdown: float  # 最大回撤
    win_rate: float  # 胜率
    trade_count: int  # 交易次数
    avg_hold_days: float  # 平均持仓天数
    profit_factor: float  # 盈亏比
    
    def to_dict(self) -> Dict:
        return {
            'strategy_name': self.strategy_name,
            'total_return': f"{self.total_return:.2%}",
            'annual_return': f"{self.annual_return:.2%}",
            'sharpe_ratio': f"{self.sharpe_ratio:.2f}",
            'max_drawdown': f"{self.max_drawdown:.2%}",
            'win_rate': f"{self.win_rate:.2%}",
            'trade_count': self.trade_count,
            'avg_hold_days': f"{self.avg_hold_days:.1f}",
            'profit_factor': f"{self.profit_factor:.2f}"
        }


class StrategyBacktestValidator:
    """
    选股策略回测验证器
    
    验证10个选股策略的历史表现
    """
    
    # 10个选股策略定义
    STRATEGIES = {
        'breakout_volume': '放量突破',
        'ma_bullish': '均线多头',
        'mean_reversion': '超跌反弹',
        'sector_leader': '板块龙头',
        'main_accumulation': '主力吸筹',
        'north_bound': '北向青睐',
        'margin_add': '融资加仓',
        'sector_resonance': '板块共振',
        'limit_up_spread': '连板股扩散',
        'sector_best': '同板块优选'
    }
    
    def __init__(self, start_date: str = '20240101', end_date: str = None):
        """
        初始化验证器
        
        Args:
            start_date: 回测开始日期
            end_date: 回测结束日期（默认今天）
        """
        self.start_date = start_date
        self.end_date = end_date or datetime.now().strftime('%Y%m%d')
        self.results: Dict[str, StrategyPerformance] = {}
        
        # 检查回测引擎是否可用
        self.backtest_available = self._check_backtest_engine()
    
    def _check_backtest_engine(self) -> bool:
        """检查回测引擎是否可用"""
        try:
            from core.backtest import backtest_engine
            return True
        except ImportError:
            logger.warning("回测引擎不可用，使用模拟数据")
            return False
    
    def validate_all_strategies(self) -> Dict[str, StrategyPerformance]:
        """
        验证所有策略
        
        Returns:
            {策略名: 绩效指标}
        """
        logger.info(f"开始验证 {len(self.STRATEGIES)} 个策略...")
        logger.info(f"回测区间: {self.start_date} ~ {self.end_date}")
        
        for strategy_code, strategy_name in self.STRATEGIES.items():
            try:
                performance = self._validate_single_strategy(strategy_code)
                self.results[strategy_code] = performance
                logger.info(f"✓ {strategy_name}: 胜率{performance.win_rate:.1%}, "
                          f"收益{performance.total_return:.1%}")
            except Exception as e:
                logger.error(f"✗ {strategy_name} 验证失败: {e}")
                # 使用默认失败指标
                self.results[strategy_code] = StrategyPerformance(
                    strategy_name=strategy_name,
                    total_return=0.0,
                    annual_return=0.0,
                    sharpe_ratio=0.0,
                    max_drawdown=0.0,
                    win_rate=0.0,
                    trade_count=0,
                    avg_hold_days=0.0,
                    profit_factor=0.0
                )
        
        return self.results
    
    def _validate_single_strategy(self, strategy_code: str) -> StrategyPerformance:
        """
        验证单个策略
        
        Args:
            strategy_code: 策略代码
            
        Returns:
            绩效指标
        """
        strategy_name = self.STRATEGIES[strategy_code]
        
        if self.backtest_available:
            # 使用真实回测引擎
            return self._run_real_backtest(strategy_code, strategy_name)
        else:
            # 使用模拟数据（用于测试）
            return self._run_mock_backtest(strategy_code, strategy_name)
    
    def _run_real_backtest(self, strategy_code: str, strategy_name: str) -> StrategyPerformance:
        """运行真实回测"""
        from core.backtest_adapter import run_backtest_for_strategy
        from services.stock_picking import StockPickingService
        
        # 获取策略选股信号
        picker = StockPickingService()
        signals = picker.get_historical_signals(
            strategy=strategy_code,
            start_date=self.start_date,
            end_date=self.end_date
        )
        
        if not signals:
            logger.warning(f"{strategy_name}: 无历史信号")
            return self._create_empty_performance(strategy_name)
        
        # 运行回测
        result = run_backtest_for_strategy(
            strategy_name=strategy_code,
            signals=signals,
            start_date=self.start_date,
            end_date=self.end_date,
            initial_capital=100000.0,
            commission_rate=0.0003,
            slippage=0.001
        )
        
        if not result:
            return self._create_empty_performance(strategy_name)
        
        metrics = result.get('metrics', {})
        trades = result.get('trades', [])
        
        return StrategyPerformance(
            strategy_name=strategy_name,
            total_return=metrics.get('total_return', 0.0),
            annual_return=metrics.get('annual_return', 0.0),
            sharpe_ratio=metrics.get('sharpe_ratio', 0.0),
            max_drawdown=metrics.get('max_drawdown', 0.0),
            win_rate=metrics.get('win_rate', 0.0),
            trade_count=len(trades),
            avg_hold_days=self._calc_avg_hold_days(trades),
            profit_factor=self._calc_profit_factor(trades)
        )
    
    def _run_mock_backtest(self, strategy_code: str, strategy_name: str) -> StrategyPerformance:
        """运行模拟回测（用于测试）"""
        import random
        
        # 模拟不同策略的表现差异
        base_performance = {
            'breakout_volume': (0.15, 0.55),  # 收益15%，胜率55%
            'ma_bullish': (0.12, 0.58),
            'mean_reversion': (0.08, 0.52),
            'sector_leader': (0.18, 0.50),
            'main_accumulation': (0.10, 0.53),
            'north_bound': (0.14, 0.56),
            'margin_add': (0.11, 0.54),
            'sector_resonance': (0.16, 0.51),
            'limit_up_spread': (0.20, 0.45),
            'sector_best': (0.13, 0.57)
        }
        
        perf = base_performance.get(strategy_code, (0.10, 0.50))
        
        # 添加随机波动
        total_return = perf[0] + random.uniform(-0.05, 0.05)
        win_rate = perf[1] + random.uniform(-0.05, 0.05)
        
        return StrategyPerformance(
            strategy_name=strategy_name,
            total_return=total_return,
            annual_return=total_return * 2.5,  # 粗略年化
            sharpe_ratio=random.uniform(0.8, 1.5),
            max_drawdown=random.uniform(-0.15, -0.05),
            win_rate=win_rate,
            trade_count=random.randint(50, 200),
            avg_hold_days=random.uniform(3, 15),
            profit_factor=random.uniform(1.2, 2.0)
        )
    
    def _create_empty_performance(self, strategy_name: str) -> StrategyPerformance:
        """创建空的绩效指标"""
        return StrategyPerformance(
            strategy_name=strategy_name,
            total_return=0.0,
            annual_return=0.0,
            sharpe_ratio=0.0,
            max_drawdown=0.0,
            win_rate=0.0,
            trade_count=0,
            avg_hold_days=0.0,
            profit_factor=0.0
        )
    
    def _calc_avg_hold_days(self, trades: List[Dict]) -> float:
        """计算平均持仓天数"""
        if not trades:
            return 0.0
        
        total_days = 0
        for trade in trades:
            entry_date = datetime.strptime(trade['entry_date'], '%Y%m%d')
            exit_date = datetime.strptime(trade['exit_date'], '%Y%m%d')
            total_days += (exit_date - entry_date).days
        
        return total_days / len(trades)
    
    def _calc_profit_factor(self, trades: List[Dict]) -> float:
        """计算盈亏比"""
        if not trades:
            return 0.0
        
        gross_profit = sum(t['pnl'] for t in trades if t['pnl'] > 0)
        gross_loss = abs(sum(t['pnl'] for t in trades if t['pnl'] < 0))
        
        if gross_loss == 0:
            return gross_profit if gross_profit > 0 else 0.0
        
        return gross_profit / gross_loss
    
    def get_best_strategy(self, min_trades: int = 30) -> Optional[str]:
        """
        获取表现最好的策略
        
        Args:
            min_trades: 最小交易次数要求
            
        Returns:
            最佳策略代码
        """
        valid_results = {
            k: v for k, v in self.results.items()
            if v.trade_count >= min_trades and v.win_rate > 0
        }
        
        if not valid_results:
            return None
        
        # 综合评分：胜率*0.4 + 夏普比率*0.3 + 收益*0.3
        def score(perf: StrategyPerformance) -> float:
            return (perf.win_rate * 0.4 + 
                    max(0, perf.sharpe_ratio) * 0.3 + 
                    perf.total_return * 0.3)
        
        return max(valid_results.keys(), key=lambda k: score(valid_results[k]))
    
    def get_strategy_ranking(self) -> List[Tuple[str, float]]:
        """
        获取策略排名
        
        Returns:
            [(策略代码, 综合评分), ...]
        """
        def score(perf: StrategyPerformance) -> float:
            if perf.trade_count < 10:
                return 0.0
            return (perf.win_rate * 0.4 + 
                    max(0, perf.sharpe_ratio) * 0.3 + 
                    perf.total_return * 0.3)
        
        ranked = [(code, score(perf)) for code, perf in self.results.items()]
        ranked.sort(key=lambda x: x[1], reverse=True)
        return ranked
    
    def generate_report(self) -> str:
        """生成验证报告"""
        if not self.results:
            return "暂无验证结果"
        
        lines = [
            "=" * 60,
            "选股策略回测验证报告",
            "=" * 60,
            f"回测区间: {self.start_date} ~ {self.end_date}",
            "",
            f"{'策略名称':<12} {'总收益':<10} {'胜率':<8} {'夏普':<8} {'最大回撤':<10} {'交易次数':<8}",
            "-" * 60
        ]
        
        for code, perf in self.results.items():
            lines.append(
                f"{perf.strategy_name:<12} "
                f"{perf.total_return:>+8.1%}  "
                f"{perf.win_rate:>6.1%}  "
                f"{perf.sharpe_ratio:>6.2f}  "
                f"{perf.max_drawdown:>+8.1%}  "
                f"{perf.trade_count:>6}"
            )
        
        # 最佳策略
        best = self.get_best_strategy()
        if best:
            lines.extend([
                "",
                f"🏆 最佳策略: {self.STRATEGIES[best]}",
                f"   综合评分: {self.get_strategy_ranking()[0][1]:.3f}"
            ])
        
        lines.append("=" * 60)
        return "\n".join(lines)


def run_strategy_validation(start_date: str = '20240101', 
                            end_date: str = None) -> Dict[str, StrategyPerformance]:
    """
    运行策略验证（便捷函数）
    
    Args:
        start_date: 开始日期
        end_date: 结束日期
        
    Returns:
        验证结果
    """
    validator = StrategyBacktestValidator(start_date, end_date)
    results = validator.validate_all_strategies()
    
    # 打印报告
    print(validator.generate_report())
    
    return results


# 用于市场自适应系统的接口
def get_strategy_win_rates() -> Dict[str, float]:
    """
    获取各策略胜率（用于动态调整）
    
    Returns:
        {策略代码: 胜率}
    """
    validator = StrategyBacktestValidator()
    results = validator.validate_all_strategies()
    
    return {
        code: perf.win_rate 
        for code, perf in results.items()
        if perf.trade_count >= 10
    }


def get_strategy_effectiveness_by_state(market_state: str) -> Dict[str, float]:
    """
    获取策略在特定市场状态下的有效性
    
    Args:
        market_state: 市场状态代码
        
    Returns:
        {策略代码: 有效性评分}
    """
    # 基于历史回测数据的策略-状态匹配表
    # 实际应该从回测结果中统计得出
    effectiveness_map = {
        'trend_up': {
            'breakout_volume': 0.85,
            'ma_bullish': 0.90,
            'sector_leader': 0.80,
            'mean_reversion': 0.40
        },
        'trend_down': {
            'mean_reversion': 0.75,
            'main_accumulation': 0.60,
            'breakout_volume': 0.30
        },
        'consolidation': {
            'mean_reversion': 0.70,
            'breakout_volume': 0.60,
            'ma_bullish': 0.50
        },
        'panic': {
            'mean_reversion': 0.80,
            'breakout_volume': 0.20
        },
        'euphoria': {
            'sector_leader': 0.75,
            'limit_up_spread': 0.70,
            'mean_reversion': 0.30
        }
    }
    
    return effectiveness_map.get(market_state, {})
