"""
回测命令行工具

用法:
    python -m backtest.cli --strategy 1 --start 20200101 --end 20241231
    python -m backtest.cli --all --start 20200101
    python -m backtest.cli --list-strategies
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import argparse
import json
from datetime import datetime

from .backtest_engine import BacktestEngine, BacktestConfig
from .strategy_adapter import StrategyAdapter


def list_strategies():
    """列出所有可用策略"""
    adapter = StrategyAdapter()
    print("=" * 50)
    print("OpenClaw 回测策略列表")
    print("=" * 50)
    for sid, name in adapter.STRATEGY_NAMES.items():
        print(f"  {sid:2d}. {name}")
    print("=" * 50)


def run_single_strategy(strategy_id: int, config: BacktestConfig):
    """回测单个策略"""
    adapter = StrategyAdapter()
    strategy_func = adapter.get_strategy(strategy_id)
    strategy_name = adapter.STRATEGY_NAMES.get(strategy_id, f"策略{strategy_id}")
    
    engine = BacktestEngine(config)
    result = engine.run(strategy_func, strategy_name)
    
    # 打印结果
    print(result.summary())
    
    # 保存结果
    save_result(result, f"backtest_strategy_{strategy_id}")
    
    return result


def run_all_strategies(config: BacktestConfig):
    """回测所有策略"""
    adapter = StrategyAdapter()
    results = []
    
    for sid in range(1, 11):
        print(f"\n{'='*50}")
        print(f"正在回测策略 {sid}: {adapter.STRATEGY_NAMES.get(sid, '')}")
        print(f"{'='*50}")
        
        try:
            result = run_single_strategy(sid, config)
            results.append({
                'strategy_id': sid,
                'strategy_name': adapter.STRATEGY_NAMES.get(sid, ''),
                'metrics': result.metrics
            })
        except Exception as e:
            print(f"策略 {sid} 回测失败: {e}")
            results.append({
                'strategy_id': sid,
                'strategy_name': adapter.STRATEGY_NAMES.get(sid, ''),
                'error': str(e)
            })
    
    # 打印对比报告
    print_comparison_report(results)
    
    return results


def print_comparison_report(results):
    """打印策略对比报告"""
    print("\n" + "=" * 80)
    print("策略对比报告")
    print("=" * 80)
    print(f"{'策略':<15} {'总收益':>10} {'年化收益':>10} {'最大回撤':>10} {'夏普比率':>10} {'胜率':>8}")
    print("-" * 80)
    
    for r in results:
        name = r.get('strategy_name', '')[:12]
        m = r.get('metrics', {})
        
        if 'error' in r:
            print(f"{name:<15} {'失败':>10}")
            continue
        
        total = m.get('total_return', 0) * 100
        annual = m.get('annual_return', 0) * 100
        drawdown = m.get('max_drawdown', 0) * 100
        sharpe = m.get('sharpe_ratio', 0)
        win_rate = m.get('win_rate', 0) * 100
        
        print(f"{name:<15} {total:>9.2f}% {annual:>9.2f}% {drawdown:>9.2f}% {sharpe:>10.3f} {win_rate:>7.1f}%")
    
    print("=" * 80)


def save_result(result, filename_prefix: str):
    """保存回测结果到文件"""
    output_dir = Path(__file__).parent / 'results'
    output_dir.mkdir(exist_ok=True)
    
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f"{filename_prefix}_{timestamp}.json"
    filepath = output_dir / filename
    
    # 准备保存的数据
    save_data = {
        'config': {
            'start_date': result.config.start_date,
            'end_date': result.config.end_date,
            'initial_capital': result.config.initial_capital,
            'commission_rate': result.config.commission_rate,
            'slippage': result.config.slippage,
        },
        'metrics': result.metrics,
        'trades_count': len(result.trades),
        'daily_nav': result.daily_nav.to_dict('records') if not result.daily_nav.empty else [],
    }
    
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(save_data, f, ensure_ascii=False, indent=2)
    
    print(f"\n结果已保存: {filepath}")


def main():
    parser = argparse.ArgumentParser(description='OpenClaw 回测系统')
    
    parser.add_argument('--list-strategies', action='store_true',
                        help='列出所有可用策略')
    parser.add_argument('--strategy', type=int, choices=range(1, 11),
                        help='回测单个策略 (1-10)')
    parser.add_argument('--all', action='store_true',
                        help='回测所有策略')
    parser.add_argument('--start', type=str, default='20200101',
                        help='开始日期 (格式: YYYYMMDD)')
    parser.add_argument('--end', type=str, default='',
                        help='结束日期 (格式: YYYYMMDD, 默认至今)')
    parser.add_argument('--capital', type=float, default=1000000,
                        help='初始资金 (默认100万)')
    parser.add_argument('--commission', type=float, default=0.0003,
                        help='手续费率 (默认万分之3)')
    parser.add_argument('--slippage', type=float, default=0.0001,
                        help='滑点 (默认万分之1)')
    
    args = parser.parse_args()
    
    # 列出策略
    if args.list_strategies:
        list_strategies()
        return
    
    # 构建配置
    config = BacktestConfig(
        start_date=args.start,
        end_date=args.end,
        initial_capital=args.capital,
        commission_rate=args.commission,
        slippage=args.slippage
    )
    
    # 执行回测
    if args.strategy:
        run_single_strategy(args.strategy, config)
    elif args.all:
        run_all_strategies(config)
    else:
        parser.print_help()


if __name__ == '__main__':
    main()
