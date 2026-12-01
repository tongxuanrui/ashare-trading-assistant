"""
回测系统适配层
连接我的选股策略和开发环境的回测引擎

使用方式:
    from core.backtest_adapter import run_backtest_for_strategy
    result = run_backtest_for_strategy(strategy_signals, start_date, end_date)
"""
import os
import sys
from datetime import datetime
from typing import List, Dict, Any, Optional
import logging

logger = logging.getLogger(__name__)

# 添加回测引擎路径
BACKTEST_PATH = os.path.join(os.path.dirname(__file__), 'backtest')
if BACKTEST_PATH not in sys.path:
    sys.path.insert(0, BACKTEST_PATH)

# 导入回测引擎
try:
    from backtest_engine import BacktestEngine
    BACKTEST_AVAILABLE = True
    logger.info("回测引擎加载成功")
except ImportError as e:
    BACKTEST_AVAILABLE = False
    logger.warning(f"回测引擎加载失败: {e}")


def create_data_source(signals: List[Dict], source_type: str = "tushare_daily") -> Any:
    """
    根据选股信号创建数据源
    
    Args:
        signals: 选股信号列表
        source_type: 数据源类型 (tushare_daily/akshare_daily/local_csv等)
        
    Returns:
        数据源对象 (UnifiedDataSource)
    """
    try:
        from core.unified_data_source import create_data_source
        return create_data_source(source_type)
    except Exception as e:
        logger.error(f"创建数据源失败: {e}")
        return None


def run_backtest_for_strategy(
    strategy_name: str,
    signals: List[Dict],
    start_date: str,
    end_date: str,
    initial_capital: float = 100000.0,
    commission_rate: float = 0.0003,
    slippage: float = 0.001
) -> Optional[Dict]:
    """
    为单个策略运行回测
    
    Args:
        strategy_name: 策略名称
        signals: 选股信号列表 [{'ts_code': '002261.SZ', 'trade_date': '20260418', 'signal': 1}]
        start_date: 开始日期 '20260101'
        end_date: 结束日期 '20260418'
        initial_capital: 初始资金
        commission_rate: 手续费率
        slippage: 滑点
        
    Returns:
        回测结果字典，包含绩效指标
    """
    if not BACKTEST_AVAILABLE:
        logger.error("回测引擎不可用")
        return None
    
    try:
        # 创建数据源
        data_source = create_data_source(signals)
        if data_source is None:
            logger.error("无法创建数据源")
            return None
        
        # 创建回测引擎
        engine = BacktestEngine(
            data_source=data_source,
            initial_capital=initial_capital,
            commission_rate=commission_rate,
            slippage=slippage
        )
        
        # 运行回测
        engine.run_backtest(start_date, end_date)
        
        # 获取结果
        metrics = engine.get_performance_metrics()
        
        logger.info(f"策略 {strategy_name} 回测完成")
        return {
            'strategy_name': strategy_name,
            'start_date': start_date,
            'end_date': end_date,
            'metrics': metrics,
            'trades': engine.trades,
            'positions_history': engine.positions_history
        }
        
    except Exception as e:
        logger.error(f"回测执行失败: {e}")
        return None


def run_backtest_for_all_strategies(
    strategies_signals: Dict[str, List[Dict]],
    start_date: str,
    end_date: str
) -> Dict[str, Any]:
    """
    为所有策略运行回测
    
    Args:
        strategies_signals: {策略名: 信号列表}
        start_date: 开始日期
        end_date: 结束日期
        
    Returns:
        {策略名: 回测结果}
    """
    results = {}
    
    for strategy_name, signals in strategies_signals.items():
        result = run_backtest_for_strategy(
            strategy_name=strategy_name,
            signals=signals,
            start_date=start_date,
            end_date=end_date
        )
        if result:
            results[strategy_name] = result
    
    return results


def format_backtest_report(result: Dict) -> str:
    """
    格式化回测报告为可读文本
    
    Args:
        result: 回测结果
        
    Returns:
        格式化报告
    """
    if not result:
        return "回测失败，无结果"
    
    metrics = result.get('metrics', {})
    
    report = f"""
━━━━━━━━━━━━━━━━━━━━━
📊 {result['strategy_name']} 回测报告
━━━━━━━━━━━━━━━━━━━━━
回测区间: {result['start_date']} ~ {result['end_date']}

【绩效指标】
总收益率: {metrics.get('total_return', 0):.2%}
年化收益率: {metrics.get('annual_return', 0):.2%}
夏普比率: {metrics.get('sharpe_ratio', 0):.2f}
最大回撤: {metrics.get('max_drawdown', 0):.2%}
胜率: {metrics.get('win_rate', 0):.2%}
交易次数: {metrics.get('trade_count', 0)}

【资金曲线】
初始资金: ¥{result.get('initial_capital', 100000):,.2f}
最终资金: ¥{metrics.get('final_value', 100000):,.2f}
━━━━━━━━━━━━━━━━━━━━━
"""
    return report


# 配置开关
ENABLE_BACKTEST = os.getenv('ENABLE_BACKTEST', 'false').lower() == 'true'

def is_backtest_enabled() -> bool:
    """检查回测功能是否启用"""
    return BACKTEST_AVAILABLE and ENABLE_BACKTEST
