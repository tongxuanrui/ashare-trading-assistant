# -*- coding: utf-8 -*-
"""
youzi 实验室入口（Phase1+，与 run.py 并存互不影响）。

    python -m youzi.lab backfill            # 1. 历史回填(tushare代理)
    python -m youzi.lab auction             # 2. 竞价博弈因子(ClickHouse)
    python -m youzi.lab board               # 3. 封板显微镜(ClickHouse)
    python -m youzi.lab backtest            # 4. 战法回测+报告
    python -m youzi.lab full                # 1→4 全跑
    python -m youzi.lab calib               # 情绪阈值校准报告
"""
import sys
import os
import argparse
import logging
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(name)s %(levelname)s %(message)s')

REPORT_DIR = r'E:\分析报告'


def cmd_backfill(a):
    from youzi.history import backfill
    backfill.run(start=a.start or '2026-01-06', end=a.end)


def cmd_auction(a):
    from youzi.micro import auction
    auction.run(start=a.start or '2026-02-02', end=a.end)


def cmd_board(a):
    from youzi.micro import board_micro
    board_micro.run(start=a.start or '2026-02-02', end=a.end)


def cmd_backtest(a):
    from youzi.tactics import engine
    from youzi.backtest import portfolio, report
    from youzi import schema_ext
    schema_ext.ensure()
    start = a.start or '2026-02-09'
    end = a.end or datetime.now().strftime('%Y-%m-%d')
    print(f"生成信号 {start} ~ {end} ...")
    signals = engine.generate_all(start, end)
    by_t = {}
    for s in signals:
        by_t[s['tactic']] = by_t.get(s['tactic'], 0) + 1
    print(f"信号: {len(signals)} 条 {by_t}")

    res = portfolio.run_backtest(signals, start, end, label='phase1')
    md = report.render(res, title=f"youzi Phase1 战法回测 {start}~{end}")
    os.makedirs(REPORT_DIR, exist_ok=True)
    out = os.path.join(REPORT_DIR, f"youzi_phase1_backtest_{datetime.now():%Y%m%d_%H%M}.md")
    with open(out, 'w', encoding='utf-8') as f:
        f.write(md)
    print(md)
    print(f"\n报告已写入: {out}")

    # 对照组：情绪闸门(退潮/冰点不进场)
    res2 = portfolio.run_backtest(signals, start, end, label='phase1-gated',
                                  stage_block=('退潮', '冰点'))
    md2 = report.render(res2, title=f"youzi Phase1 回测·情绪闸门版(退潮/冰点空仓) {start}~{end}")
    out2 = os.path.join(REPORT_DIR, f"youzi_phase1_backtest_gated_{datetime.now():%Y%m%d_%H%M}.md")
    with open(out2, 'w', encoding='utf-8') as f:
        f.write(md2)
    print(f"情绪闸门版报告: {out2}")


def cmd_calib(a):
    """情绪阈值校准：回填后的真实分布 vs 拍脑袋阈值。"""
    from youzi.db import get_conn
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT trade_date, stage, limit_up_count, promotion_rate, break_rate, money_effect "
        "FROM emotion_cycle_daily ORDER BY trade_date")]
    conn.close()
    if not rows:
        print("emotion_cycle_daily 为空，先跑 backfill"); return
    import statistics as st
    pr = [r['promotion_rate'] for r in rows if r['promotion_rate'] is not None]
    me = [r['money_effect'] for r in rows if r['money_effect'] is not None]
    lu = [r['limit_up_count'] for r in rows]
    def pct(xs, q):
        xs = sorted(xs)
        return xs[int(q * (len(xs) - 1))]
    print(f"样本 {len(rows)} 天: {rows[0]['trade_date']} ~ {rows[-1]['trade_date']}")
    print(f"晋级率: p10={pct(pr,.1):.0%} p25={pct(pr,.25):.0%} 中位={pct(pr,.5):.0%} "
          f"p75={pct(pr,.75):.0%} p90={pct(pr,.9):.0%}  当前退潮线25%")
    print(f"赚钱效应: p10={pct(me,.1):+.1%} 中位={pct(me,.5):+.1%} p90={pct(me,.9):+.1%}")
    print(f"涨停家数: p10={pct(lu,.1)} 中位={pct(lu,.5)} p90={pct(lu,.9)}  当前冰点线<20")
    from collections import Counter
    print("阶段分布:", dict(Counter(r['stage'] for r in rows)))


def cmd_backtest_v2(a):
    """v2 样本外检验：训练段参照 + 验证段(2026)一次性检验。"""
    from youzi.tactics import engine_v2
    from youzi.backtest import portfolio, report
    from youzi import schema_ext
    schema_ext.ensure()
    for label, s, e in [('v2-train', '2025-06-03', '2025-12-31'),
                        ('v2-valid', '2026-01-01', a.end or '2026-06-11')]:
        signals = engine_v2.generate_all(s, e)
        print(f"\n===== {label} {s}~{e}  信号 {len(signals)} 条 =====")
        res = portfolio.run_backtest(signals, s, e, label=label)
        md = report.render(res, title=f"youzi v2 W2S-X {label} {s}~{e}")
        out = os.path.join(REPORT_DIR, f"youzi_{label}_{datetime.now():%Y%m%d_%H%M}.md")
        with open(out, 'w', encoding='utf-8') as f:
            f.write(md)
        print(md)
        print(f"报告: {out}")


def cmd_risk(a):
    from youzi import risk_scan
    risk_scan.run(a.start, morning=getattr(a, 'morning', False))


def cmd_study(a):
    from youzi.backtest import factor_study
    md = factor_study.run()
    os.makedirs(REPORT_DIR, exist_ok=True)
    out = os.path.join(REPORT_DIR, f"youzi_factor_study_{datetime.now():%Y%m%d_%H%M}.md")
    with open(out, 'w', encoding='utf-8') as f:
        f.write(md)
    print(md)
    print(f"\n报告已写入: {out}")


def cmd_full(a):
    cmd_backfill(a); cmd_auction(a); cmd_board(a); cmd_backtest(a)


def main():
    p = argparse.ArgumentParser(prog='youzi.lab')
    sub = p.add_subparsers(dest='cmd', required=True)
    for name, fn in [('backfill', cmd_backfill), ('auction', cmd_auction),
                     ('board', cmd_board), ('backtest', cmd_backtest),
                     ('calib', cmd_calib), ('study', cmd_study),
                     ('backtest-v2', cmd_backtest_v2), ('risk', cmd_risk),
                     ('full', cmd_full)]:
        sp = sub.add_parser(name)
        sp.add_argument('--start', default=None)
        sp.add_argument('--end', default=None)
        if name == 'risk':
            sp.add_argument('--morning', action='store_true')
        sp.set_defaults(func=fn)
    a = p.parse_args()
    a.func(a)


if __name__ == '__main__':
    main()
