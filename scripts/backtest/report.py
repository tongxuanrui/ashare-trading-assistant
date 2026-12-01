"""回测报告生成"""
import csv
import os
from datetime import datetime
from tabulate import tabulate


def print_report(trades: list, metrics: dict, params: dict):
    """终端输出回测报告"""
    threshold = params.get("score_threshold", 80)
    hold_days = params.get("hold_days", 5)
    start = params.get("start_date", "")
    end = params.get("end_date", "")
    pool_size = len(params.get("stock_pool", []))

    print(f"\n{'='*64}")
    print(f"  回测报告：评分≥{threshold}分策略（持有{hold_days}天）")
    print(f"{'='*64}")
    print(f"  回测区间：{_fmt_date(start)} 至 {_fmt_date(end)}")
    print(f"  股票池：{pool_size}只")
    print(f"{'='*64}")

    # 交易记录表
    if trades:
        rows = []
        for i, t in enumerate(trades, 1):
            ret = _pct(t["return_pct"])
            mkt = _pct(t["market_return"])
            exc = _pct(t["excess_return"])
            rows.append([
                i, t["date"][4:], t["name"], t["score"],
                f"{t['buy_price']:.2f}", f"{t['sell_price']:.2f}",
                ret, mkt, exc,
            ])
        headers = ["序号", "日期", "股票", "评分", "买入价", "卖出价", "收益率", "大盘", "超额"]
        print(f"\n【交易记录】（共{len(trades)}笔）")
        print(tabulate(rows, headers=headers, tablefmt="grid", stralign="center"))
    else:
        print("\n【交易记录】无信号触发")

    # 统计指标
    m = metrics
    print(f"\n【统计指标】")
    print(f"  总信号次数：{m['total_signals']}")
    if params.get('stop_loss') or params.get('take_profit'):
        exit_conditions = []
        if params.get('stop_loss'):
            exit_conditions.append(f"止损{params['stop_loss']}%")
        if params.get('take_profit'):
            exit_conditions.append(f"止盈{params['take_profit']}%")
        print(f"  退出条件：{', '.join(exit_conditions)}")
        exit_reasons = {}
        for t in trades:
            reason = t.get('exit_reason', '到期')
            exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
        if exit_reasons:
            print(f"  退出分布：", end="")
            for reason, count in exit_reasons.items():
                print(f"{reason}{count}笔 ", end="")
            print()
    if params.get('market_filter'):
        print(f"  大盘过滤：启用（沪深300<MA20时不交易）")
    print(f"  胜率：{m['win_rate']}%")
    print(f"  平均收益：{_pct(m['avg_return'])}")
    print(f"  平均盈利：{_pct(m['avg_win'])}")
    print(f"  平均亏损：{_pct(m['avg_loss'])}")
    print(f"  盈亏比：{m['profit_loss_ratio']}")
    print(f"  最大回撤：{m['max_drawdown']}%")
    print(f"  总收益：{_pct(m['total_return'])}")
    print(f"  大盘收益：{_pct(m['market_return'])}")
    tag = "✅" if m["excess_return"] > 0 else "❌"
    print(f"  超额收益：{_pct(m['excess_return'])} {tag}")
    print(f"  夏普比率：{m['sharpe_ratio']}")
    print()


def print_comparison(results: list):
    """多策略对比输出"""
    print(f"\n{'='*64}")
    print(f"  多策略对比")
    print(f"{'='*64}")
    rows = []
    for r in results:
        m = r["metrics"]
        rows.append([
            f"≥{r['threshold']}",
            m["total_signals"], f"{m['win_rate']}%",
            _pct(m["avg_return"]), f"{m['profit_loss_ratio']}",
            f"{m['max_drawdown']}%", _pct(m["total_return"]),
            _pct(m["excess_return"]),
        ])
    headers = ["阈值", "信号数", "胜率", "平均收益", "盈亏比", "最大回撤", "总收益", "超额收益"]
    print(tabulate(rows, headers=headers, tablefmt="grid", stralign="center"))
    print()


def print_factor_analysis(analysis: list):
    """单因子分析输出"""
    print(f"\n{'='*64}")
    print(f"  单因子贡献分析")
    print(f"{'='*64}")
    rows = []
    for a in analysis:
        rows.append([
            a["factor"], a["high_count"],
            _pct(a["high_avg_return"]), a["low_count"],
            _pct(a["low_avg_return"]), _pct(a["spread"]),
        ])
    headers = ["因子", "高分组笔数", "高分组收益", "低分组笔数", "低分组收益", "收益差"]
    print(tabulate(rows, headers=headers, tablefmt="grid", stralign="center"))
    print()


def export_csv(trades: list, output_dir: str) -> str:
    """导出交易记录到 CSV，返回文件路径"""
    os.makedirs(output_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(output_dir, f"backtest_results_{ts}.csv")
    if not trades:
        return path
    fields = ["date", "stock", "name", "score", "buy_price", "sell_price",
              "return_pct", "market_return", "excess_return"]
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(trades)
    return path


def _fmt_date(d: str) -> str:
    if len(d) == 8:
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return d


def _pct(v) -> str:
    return f"+{v:.1f}%" if v > 0 else f"{v:.1f}%"
