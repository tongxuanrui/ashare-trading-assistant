"""回测系统入口脚本"""
import argparse
import json
import os
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if not __package__:
    sys.path.insert(0, os.path.dirname(SCRIPTS_DIR))

from scripts.backtest.engine import BacktestEngine, MissingBacktestAdapter
from scripts.backtest.metrics import calculate_metrics

DEFAULT_POOL = [
    "000762.SZ", "002261.SZ", "600010.SH", "600206.SH", "601857.SH",
    "600030.SH", "300803.SZ", "300189.SZ", "002896.SZ", "600519.SH",
]


def load_pool():
    config_path = os.path.join(SCRIPTS_DIR, "config.json")
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            pool = json.load(f).get("watchlist", [])
            if pool:
                return pool
    return DEFAULT_POOL


def run_single(engine, args, threshold=None, stop_loss=None, take_profit=None, market_filter=None, config_path=None):
    th = threshold or args.threshold
    sl = stop_loss if stop_loss is not None else getattr(args, 'stop_loss', None)
    tp = take_profit if take_profit is not None else getattr(args, 'take_profit', None)
    mf = market_filter if market_filter is not None else getattr(args, 'market_filter', False)
    cp = config_path or getattr(args, 'config', None)
    pool = args.pool if args.pool else load_pool()
    params = {
        "stock_pool": pool,
        "start_date": args.start,
        "end_date": args.end,
        "hold_days": args.hold,
        "score_threshold": th,
        "stop_loss": sl,
        "take_profit": tp,
        "market_filter": mf,
        "initial_capital": 100000,
    }
    trades = engine.run(**params)
    metrics = calculate_metrics(trades)
    return trades, metrics, params


def main():
    parser = argparse.ArgumentParser(description="旧回测入口，公开版不含 utils.data_fetcher 和 stock_scorer")
    parser.add_argument("--start", default="20260101", help="开始日期 YYYYMMDD")
    parser.add_argument("--end", default="20260402", help="结束日期 YYYYMMDD")
    parser.add_argument("--hold", type=int, default=5, help="持有天数")
    parser.add_argument("--threshold", type=float, default=80, help="评分阈值")
    parser.add_argument("--pool", nargs="+", help="指定股票池（如 000762.SZ 600010.SH）")
    parser.add_argument("--compare-thresholds", action="store_true", help="对比多个阈值")
    parser.add_argument("--factor-analysis", action="store_true", help="单因子贡献分析")
    parser.add_argument("--stop-loss", type=float, default=None, help="止损比例，如 -5 表示跌5%%止损")
    parser.add_argument("--take-profit", type=float, default=None, help="止盈比例，如 10 表示涨10%%止盈")
    parser.add_argument("--market-filter", action="store_true", help="启用大盘过滤（沪深300<MA20时不交易）")
    parser.add_argument("--config", type=str, default=None, help="指定配置文件路径")
    parser.add_argument("--no-csv", action="store_true", help="不导出CSV")
    args = parser.parse_args()

    try:
        engine = BacktestEngine(config_path=args.config)
    except MissingBacktestAdapter as exc:
        parser.error(str(exc))

    from scripts.backtest.report import (
        print_report, print_comparison, print_factor_analysis, export_csv,
    )

    if args.compare_thresholds:
        results = []
        for th in [60, 70, 80]:
            print(f"\n--- 阈值 ≥{th} ---")
            trades, metrics, params = run_single(engine, args, threshold=th)
            results.append({"threshold": th, "trades": trades, "metrics": metrics})
            print_report(trades, metrics, params)
        print_comparison(results)

    elif args.factor_analysis:
        # 用较低阈值获取更多信号用于分析
        trades, metrics, params = run_single(engine, args, threshold=50)
        print_report(trades, metrics, params)
        analysis = engine.factor_analysis(trades)
        print_factor_analysis(analysis)

    else:
        trades, metrics, params = run_single(engine, args)
        print_report(trades, metrics, params)

        if not args.no_csv and trades:
            csv_dir = os.path.join(SCRIPTS_DIR, "data")
            path = export_csv(trades, csv_dir)
            print(f"  CSV 已导出: {path}")


if __name__ == "__main__":
    main()
