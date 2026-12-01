# -*- coding: utf-8 -*-
"""
因子有效性研究 —— 游资口诀的统计证伪/证实。

每个研究都是事件研究：用 D 日微观特征分桶，看 D+1 真实表现。
输出 markdown，供校准战法参数与情绪阈值（描述性研究，明确标注样本期）。
"""
from youzi.db import get_conn


def _rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args)]


def _bucket(rows, key_fn, val_key='nd_open'):
    g = {}
    for r in rows:
        k = key_fn(r)
        if k is None:
            continue
        g.setdefault(k, []).append(r)
    out = []
    for k in sorted(g):
        xs = [r[val_key] for r in g[k] if r[val_key] is not None]
        if not xs:
            continue
        win = sum(1 for x in xs if x > 0)
        out.append({'bucket': k, 'n': len(xs),
                    'avg': round(sum(xs) / len(xs), 2),
                    'win%': round(win / len(xs) * 100, 1),
                    'med': round(sorted(xs)[len(xs) // 2], 2)})
    return out


def _tbl(rows, title):
    L = [f"### {title}", '', '| 分桶 | 样本 | 次日均值% | 胜率% | 中位% |', '|---|---|---|---|---|']
    for r in rows:
        L.append(f"| {r['bucket']} | {r['n']} | {r['avg']:+.2f} | {r['win%']} | {r['med']:+.2f} |")
    L.append('')
    return '\n'.join(L)


def run() -> str:
    conn = get_conn()
    L = ['# 游资口诀 × 微观结构 —— 因子有效性研究', '']
    span = conn.execute("SELECT min(trade_date), max(trade_date) FROM board_micro").fetchone()
    L.append(f"样本期: {span[0]} ~ {span[1]}（board_micro × limit_up_history 全市场涨停事件）\n")

    # ============ 研究1：封板微观特征 → 次日开盘溢价 ============
    rows = _rows(conn, """
        SELECT m.*, h.next_day_open nd_open, h.next_day_close nd_close,
               h.board_num, h.open_times
        FROM board_micro m JOIN limit_up_history h
          ON h.trade_date=m.trade_date AND h.code=m.code
        WHERE h.next_day_open IS NOT NULL AND m.closed_sealed=1""")
    L.append(f"## 研究1：封板质量 → 次日开盘溢价（n={len(rows)}）\n")

    L.append(_tbl(_bucket(rows, lambda r: (
        '1.一字板' if r['yiziban'] else
        '2.开盘秒板(9:35前封死)' if (r['first_seal'] or '') <= '09:35:00' else
        '3.早盘板(10:30前)' if (r['first_seal'] or '') <= '10:30:00' else
        '4.午前板(11:30前)' if (r['first_seal'] or '') <= '11:30:00' else
        '5.午后板(14:00前)' if (r['first_seal'] or '') <= '14:00:00' else
        '6.尾盘板(14:00后)')), '封板时间 vs 次日开盘溢价（口诀：早板强尾板弱)'))

    L.append(_tbl(_bucket(rows, lambda r: (
        None if r['seal_decay'] is None else
        '1.封单只增不减(decay≤0)' if r['seal_decay'] <= 0 else
        '2.微衰减(0~30%)' if r['seal_decay'] <= 0.3 else
        '3.中衰减(30~70%)' if r['seal_decay'] <= 0.7 else
        '4.大撤单(>70%)')), '封单衰减 vs 次日开盘溢价（假封单检测)'))

    L.append(_tbl(_bucket(rows, lambda r: (
        '1.从未开板' if (r['open_cnt'] or 0) == 0 else
        '2.开1次' if r['open_cnt'] == 1 else
        '3.开2-3次' if r['open_cnt'] <= 3 else
        '4.开4次+')), '开板次数(快照级) vs 次日开盘溢价'))

    L.append(_tbl(_bucket(rows, lambda r: (
        '2.尾盘回封(14:30后)' if r['late_reseal'] else '1.非尾盘回封'),
        ), '尾盘回封 vs 次日开盘溢价（盘感篇：尾盘偷袭板次日低开)'))

    L.append(_tbl(_bucket(rows, lambda r: (
        None if r['yiziban'] else
        '1.秒封(<30s)' if (r['seal_secs'] or 9e9) < 30 else
        '2.快封(30s~5min)' if r['seal_secs'] < 300 else
        '3.慢封(5~30min)' if r['seal_secs'] < 1800 else
        '4.磨封(>30min)'), ), '扫板速度(触板→封死) vs 次日开盘溢价'))

    L.append(_tbl(_bucket(rows, lambda r: (
        None if r['yiziban'] else
        '1.巨量扫板(>1亿)' if (r['sweep_amt_60s'] or 0) > 1e8 else
        '2.大额(3000万~1亿)' if r['sweep_amt_60s'] > 3e7 else
        '3.中等(1000~3000万)' if r['sweep_amt_60s'] > 1e7 else
        '4.小单磨板(<1000万)'), ), '封板前60秒吃单金额 vs 次日开盘溢价'))

    # ============ 研究2：竞价诱多 → 当日表现 ============
    rows2 = _rows(conn, """
        SELECT a.pull_pct, a.gap_pct, a.auc_ratio,
               (b.close/b.open-1)*100 AS nd_open    -- 这里复用字段名: 当日开盘→收盘
        FROM auction_daily a JOIN daily_bars b
          ON b.trade_date=a.trade_date AND b.code=a.code
        WHERE a.gap_pct > 2 AND b.open > 0""")
    L.append(f"## 研究2：高开股(gap>2%)的竞价行为 → 当日开盘→收盘（n={len(rows2)}）\n")
    L.append(_tbl(_bucket(rows2, lambda r: (
        None if r['pull_pct'] is None else
        '1.9:20后抬价(pull>+1%)' if r['pull_pct'] > 1 else
        '2.平稳(±1%)' if r['pull_pct'] >= -1 else
        '3.塌价1~3%(轻度诱多)' if r['pull_pct'] >= -3 else
        '4.塌价>3%(重度诱多)'), ), '9:20前后虚拟价变化 vs 当日盘中表现（诱多检测)'))
    L.append(_tbl(_bucket(rows2, lambda r: (
        None if r['auc_ratio'] is None else
        '1.竞价爆量(>3%昨量)' if r['auc_ratio'] > 0.03 else
        '2.放量(1~3%)' if r['auc_ratio'] > 0.01 else
        '3.常量(0.3~1%)' if r['auc_ratio'] > 0.003 else
        '4.缩量(<0.3%)'), ), '竞价量比 vs 当日盘中表现（承接力)'))

    # ============ 研究3：情绪阶段 → 次日打板赚钱效应 ============
    rows3 = _rows(conn, """
        SELECT e.stage, h.next_day_open nd_open
        FROM emotion_cycle_daily e JOIN limit_up_history h ON h.trade_date=e.trade_date
        WHERE h.next_day_open IS NOT NULL""")
    L.append(f"## 研究3：当日情绪阶段 → 当日涨停股次日开盘溢价（n={len(rows3)}）\n")
    L.append(_tbl(_bucket(rows3, lambda r: r['stage']), '情绪阶段 vs 次日溢价（退潮空仓纪律的统计依据)'))

    # 阶段分布
    from collections import Counter
    cnt = Counter(r['stage'] for r in _rows(conn, "SELECT stage FROM emotion_cycle_daily"))
    L.append(f"\n情绪阶段天数分布: {dict(cnt)}\n")
    L.append('> 描述性研究。事件重叠/市场环境未控制，解读需谨慎；用于阈值校准方向而非精确预测。')
    conn.close()
    return '\n'.join(L)


if __name__ == '__main__':
    print(run())
