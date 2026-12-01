# -*- coding: utf-8 -*-
"""回测报告 —— 月度收益/胜率/盈亏比/回撤 + 战法×情绪阶段分层。诚实呈现，不修饰。"""
from collections import defaultdict


def _monthly(equity_curve):
    """月度收益率（按月末权益环比）。"""
    if not equity_curve:
        return []
    by_month = {}
    for d, eq in equity_curve:
        by_month[d[:7]] = eq          # 覆盖到月末
    months = sorted(by_month)
    out = []
    prev = equity_curve[0][1]
    # 用首日权益作为第一个月的基数
    first_month = equity_curve[0][0][:7]
    base = prev
    for m in months:
        eq = by_month[m]
        ret = (eq / base - 1) * 100
        out.append((m, round(ret, 2), eq))
        base = eq
    return out


def _max_drawdown(equity_curve):
    peak, mdd = 0.0, 0.0
    for _, eq in equity_curve:
        peak = max(peak, eq)
        if peak > 0:
            mdd = min(mdd, (eq / peak - 1) * 100)
    return round(mdd, 2)


def _bucket_stats(trades, key):
    g = defaultdict(list)
    for t in trades:
        g[t[key]].append(t['ret_pct'])
    rows = []
    for k, rets in sorted(g.items()):
        n = len(rets)
        wins = [r for r in rets if r > 0]
        loss = [r for r in rets if r <= 0]
        pf = (sum(wins) / abs(sum(loss))) if loss and sum(loss) != 0 else float('inf')
        rows.append({'bucket': k, 'n': n, 'win_rate': round(len(wins) / n * 100, 1),
                     'avg': round(sum(rets) / n, 2),
                     'avg_win': round(sum(wins) / len(wins), 2) if wins else 0,
                     'avg_loss': round(sum(loss) / len(loss), 2) if loss else 0,
                     'pf': round(pf, 2) if pf != float('inf') else '∞'})
    return rows


def render(result: dict, title='youzi 战法回测') -> str:
    trades = result['trades']
    ec = result['equity_curve']
    L = [f"# {title}", '']
    L.append(f"run_id: `{result['run_id']}`  配置: {result['cfg']}")
    L.append('')
    if not trades:
        L.append('**无成交。**')
        return '\n'.join(L)

    n = len(trades)
    rets = [t['ret_pct'] for t in trades]
    wins = [r for r in rets if r > 0]
    total_ret = (ec[-1][1] / ec[0][1] - 1) * 100 if ec else 0
    L.append(f"## 总览")
    L.append(f"- 区间: {ec[0][0]} ~ {ec[-1][0]}（{len(ec)} 个交易日）")
    L.append(f"- 总收益: **{total_ret:+.2f}%**  最大回撤: **{_max_drawdown(ec)}%**")
    L.append(f"- 交易次数: {n}  胜率: {len(wins)/n*100:.1f}%  单笔均值: {sum(rets)/n:+.2f}%")
    L.append('')

    L.append('## 月度收益（目标对照: 5-10%/月）')
    L.append('| 月份 | 收益% | 月末权益 |')
    L.append('|---|---|---|')
    for m, r, eq in _monthly(ec):
        flag = ' ✅' if 5 <= r <= 999 else (' ⚠️' if r > 0 else ' ❌')
        L.append(f"| {m} | {r:+.2f}{flag} | {eq:,.0f} |")
    L.append('')

    L.append('## 分战法')
    L.append('| 战法 | 笔数 | 胜率% | 均收益% | 均赢% | 均亏% | 盈亏比 |')
    L.append('|---|---|---|---|---|---|---|')
    for s in _bucket_stats(trades, 'tactic'):
        L.append(f"| {s['bucket']} | {s['n']} | {s['win_rate']} | {s['avg']:+.2f} "
                 f"| {s['avg_win']:+.2f} | {s['avg_loss']:+.2f} | {s['pf']} |")
    L.append('')

    L.append('## 分情绪阶段（入场信号日阶段）')
    L.append('| 阶段 | 笔数 | 胜率% | 均收益% | 均赢% | 均亏% | 盈亏比 |')
    L.append('|---|---|---|---|---|---|---|')
    for s in _bucket_stats(trades, 'stage'):
        L.append(f"| {s['bucket']} | {s['n']} | {s['win_rate']} | {s['avg']:+.2f} "
                 f"| {s['avg_win']:+.2f} | {s['avg_loss']:+.2f} | {s['pf']} |")
    L.append('')

    worst = sorted(trades, key=lambda t: t['ret_pct'])[:5]
    best = sorted(trades, key=lambda t: -t['ret_pct'])[:5]
    L.append('## 最好/最差 5 笔')
    L.append('| 方向 | 日期 | 代码 | 名称 | 战法 | 收益% |')
    L.append('|---|---|---|---|---|---|')
    for t in best:
        L.append(f"| 最好 | {t['entry_date']} | {t['code']} | {t['name']} | {t['tactic']} | {t['ret_pct']:+.2f} |")
    for t in worst:
        L.append(f"| 最差 | {t['entry_date']} | {t['code']} | {t['name']} | {t['tactic']} | {t['ret_pct']:+.2f} |")
    L.append('')
    L.append('> 影子研究产物，仅供验证，不构成操作建议。样本期 2026-02~06 单一市场环境，'
             '结论外推需谨慎。参数为预注册值（tactics/engine.py PARAMS），未做结果导向调参。')
    return '\n'.join(L)
