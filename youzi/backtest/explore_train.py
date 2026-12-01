# -*- coding: utf-8 -*-
"""
训练段探索（2025-06-03 ~ 2025-12-31）—— 只看"可交易收益"。

v1 预注册战法已被诚实回测证伪（-89.6%）。本脚本在训练段上系统探索
"T+1 真实可成交路径"的条件期望，为 v2 规则提供依据；
v2 将只在验证段（2026-01-01~2026-06-11）做一次样本外检验。

可交易路径定义：
  P1（板后接力）: D 涨停 → D+1 开盘买(非一字开) → D+2 开盘卖
  P2（竞价决策）: D-1 某事件 → D 9:25 按竞价因子决策 → D 开盘买 → D+1 开盘卖
成本按双边 25bp 计入。
"""
from youzi.db import get_conn

COST = 0.25   # 双边合计 %

TRAIN = ('2025-06-03', '2025-12-31')


def _tradeable_p1(conn, start, end):
    """每个涨停事件的 D+1开→D+2开 可交易收益（剔 D+1 一字开盘）。"""
    rows = [dict(r) for r in conn.execute("""
        WITH days AS (SELECT DISTINCT trade_date FROM daily_bars ORDER BY trade_date)
        SELECT h.trade_date d, h.code, h.board_num, h.open_times,
               m.first_seal, m.open_cnt, m.seal_decay, m.late_reseal, m.yiziban,
               m.sweep_amt_60s, m.max_seal_vol, m.limit_price,
               b1.open o1, b1.pre_close pc1, b1.high h1, b1.low l1, b1.close c1,
               b2.open o2,
               a.gap_pct g1, a.pull_pct p1, a.auc_ratio ar1
        FROM limit_up_history h
        JOIN board_micro m ON m.trade_date=h.trade_date AND m.code=h.code
        JOIN days d1 ON d1.trade_date = (SELECT min(trade_date) FROM days WHERE trade_date > h.trade_date)
        JOIN days d2 ON d2.trade_date = (SELECT min(trade_date) FROM days WHERE trade_date > d1.trade_date)
        JOIN daily_bars b1 ON b1.trade_date=d1.trade_date AND b1.code=h.code
        JOIN daily_bars b2 ON b2.trade_date=d2.trade_date AND b2.code=h.code
        LEFT JOIN auction_daily a ON a.trade_date=d1.trade_date AND a.code=h.code
        WHERE h.trade_date BETWEEN ? AND ?
    """, (start, end))]
    out = []
    for r in rows:
        if not r['o1'] or not r['o2'] or not r['pc1']:
            continue
        # D+1 一字开（开盘≈涨停价）买不进
        lim1 = round(r['pc1'] * (1.1 if not str(r['code']).startswith(('30', '68')) else 1.2), 2)
        if r['o1'] >= lim1 - 0.005:
            continue
        r['ret'] = (r['o2'] / r['o1'] - 1) * 100 - COST
        out.append(r)
    return out


def _tbl(events, key_fn, title, val='ret'):
    g = {}
    for e in events:
        k = key_fn(e)
        if k is None:
            continue
        g.setdefault(k, []).append(e[val])
    L = [f"### {title}", '| 分桶 | n | 均值% | 胜率% | 中位% |', '|---|---|---|---|---|']
    for k in sorted(g):
        xs = g[k]
        if len(xs) < 5:
            continue
        win = sum(1 for x in xs if x > 0) / len(xs) * 100
        med = sorted(xs)[len(xs) // 2]
        L.append(f"| {k} | {len(xs)} | {sum(xs)/len(xs):+.2f} | {win:.1f} | {med:+.2f} |")
    return '\n'.join(L) + '\n'


def run(start=TRAIN[0], end=TRAIN[1]) -> str:
    conn = get_conn()
    L = [f"# 训练段可交易收益探索 {start} ~ {end}", '',
         "路径 P1：D涨停 → D+1开盘买(剔一字开) → D+2开盘卖，含25bp成本", '']
    ev = _tradeable_p1(conn, start, end)
    L.append(f"P1 总样本: {len(ev)}，无条件均值 {sum(e['ret'] for e in ev)/len(ev):+.2f}%（追板基线）\n")

    L.append(_tbl(ev, lambda e: ('1.一字' if e['yiziban'] else
                                 '2.秒板9:35前' if (e['first_seal'] or '') <= '09:35:00' else
                                 '3.早盘' if (e['first_seal'] or '') <= '10:30:00' else
                                 '4.午前' if (e['first_seal'] or '') <= '11:30:00' else
                                 '5.午后' if (e['first_seal'] or '') <= '14:00:00' else '6.尾盘'),
                  'D日封板时间 → P1收益'))
    L.append(_tbl(ev, lambda e: f"{int(min(e['board_num'] or 1, 5))}板", 'D日连板数 → P1收益'))
    L.append(_tbl(ev, lambda e: ('1.尾盘回封' if e['late_reseal'] else '2.正常'), '尾盘回封 → P1收益'))
    L.append(_tbl(ev, lambda e: (None if e['g1'] is None else
                                 '1.低开<-3' if e['g1'] < -3 else
                                 '2.小低开-3~0' if e['g1'] < 0 else
                                 '3.平开0~2' if e['g1'] < 2 else
                                 '4.中高开2~5' if e['g1'] < 5 else '5.大高开>5'),
                  'D+1竞价缺口 → P1收益（买在开盘）'))
    L.append(_tbl(ev, lambda e: (None if e['p1'] is None else
                                 '1.920后抬价>1' if e['p1'] > 1 else
                                 '2.平稳' if e['p1'] >= -1 else '3.塌价<-1'),
                  'D+1竞价pull → P1收益'))
    L.append(_tbl(ev, lambda e: (None if e['ar1'] is None else
                                 '1.爆量>3%' if e['ar1'] > 0.03 else
                                 '2.放量1-3%' if e['ar1'] > 0.01 else
                                 '3.常量0.3-1%' if e['ar1'] > 0.003 else '4.缩量<0.3%'),
                  'D+1竞价量比 → P1收益'))
    # 组合条件：好板 × 温和竞价
    L.append(_tbl(ev, lambda e: (
        '1.好板+平稳竞价' if ((e['first_seal'] or '99') <= '10:30:00' and not e['late_reseal']
                          and (e['open_cnt'] or 0) <= 1 and e['g1'] is not None and 0 <= e['g1'] < 5
                          and e['p1'] is not None and e['p1'] > -1) else
        '2.其他'), '组合: 早盘好板 × D+1平稳竞价(0≤gap<5,无诱多) → P1'))
    # 连板分层 × 竞价
    L.append(_tbl([e for e in ev if (e['board_num'] or 1) >= 2],
                  lambda e: (None if e['g1'] is None else
                             '1.gap0~5+无塌价' if (0 <= e['g1'] < 5 and (e['p1'] or 0) > -1) else '2.其他'),
                  '2板以上 × D+1竞价温和 → P1'))

    # ---- P2: 昨弱今竞价（w2s 复盘，但探索全部 gap 区间与反向条件）----
    rows = [dict(r) for r in conn.execute("""
        WITH days AS (SELECT DISTINCT trade_date FROM daily_bars ORDER BY trade_date)
        SELECT w.trade_date d0, w.code,
               a.gap_pct g, a.pull_pct p, a.auc_ratio ar,
               b1.open o1, b2.open o2
        FROM (
            SELECT trade_date, code FROM break_board_history
            UNION
            SELECT h.trade_date, h.code FROM limit_up_history h
            LEFT JOIN board_micro m ON m.trade_date=h.trade_date AND m.code=h.code
            WHERE (h.open_times>=2 OR m.seal_decay>0.5 OR m.late_reseal=1)
        ) w
        JOIN days d1 ON d1.trade_date = (SELECT min(trade_date) FROM days WHERE trade_date > w.trade_date)
        JOIN days d2 ON d2.trade_date = (SELECT min(trade_date) FROM days WHERE trade_date > d1.trade_date)
        JOIN auction_daily a ON a.trade_date=d1.trade_date AND a.code=w.code
        JOIN daily_bars b1 ON b1.trade_date=d1.trade_date AND b1.code=w.code
        JOIN daily_bars b2 ON b2.trade_date=d2.trade_date AND b2.code=w.code
        WHERE w.trade_date BETWEEN ? AND ?
    """, (start, end))]
    ev2 = []
    for r in rows:
        if not r['o1'] or not r['o2']:
            continue
        r['ret'] = (r['o2'] / r['o1'] - 1) * 100 - COST
        ev2.append(r)
    L.append(f"\n路径 P2：D-1弱(炸板/烂板) → D开盘买 → D+1开盘卖。总样本 {len(ev2)}，"
             f"无条件均值 {sum(e['ret'] for e in ev2)/len(ev2):+.2f}%\n")
    L.append(_tbl(ev2, lambda e: (None if e['g'] is None else
                                  '1.深低开<-5' if e['g'] < -5 else
                                  '2.低开-5~-2' if e['g'] < -2 else
                                  '3.微低开-2~0' if e['g'] < 0 else
                                  '4.平高开0~3' if e['g'] < 3 else
                                  '5.高开3~7' if e['g'] < 7 else '6.大高开>7'),
                  '昨弱 × 今竞价缺口 → P2收益'))
    L.append(_tbl(ev2, lambda e: (
        '1.高开+抬价+非爆量' if (e['g'] is not None and 1 <= e['g'] <= 7
                           and (e['p'] or 0) > 0.5 and (e['ar'] or 1) < 0.03) else
        '2.其他'), '组合: 昨弱+高开1~7%+9:20后仍抬价+竞价非爆量 → P2'))

    # ---- P3: 竞价预测封板（半路截胡）：全市场 9:25 竞价签名 → D开盘买 → D+1开盘卖 ----
    # 预注册签名（跑前已定，见代码注释，不迭代）：
    #   S1: 3≤gap≤7 & pull>0 & 0.5%≤竞价量比≤3% & 开盘价≥3元   温和高开+抬价+适度放量
    #   S2: 2≤gap≤6 & pull>1 & 量比>1% & 昨日未涨停             首板预备(避开昨日板溢价兑现)
    #   S3: gap≥2 & pull>1                                       纯9:20后抬价
    rows3 = [dict(r) for r in conn.execute("""
        WITH days AS (SELECT DISTINCT trade_date FROM daily_bars ORDER BY trade_date)
        SELECT a.trade_date d, a.code, a.gap_pct g, a.pull_pct p, a.auc_ratio ar,
               b1.open o1, b1.pre_close pc1, b2.open o2,
               (SELECT 1 FROM limit_up_history h
                 WHERE h.code=a.code AND h.trade_date =
                   (SELECT max(trade_date) FROM days WHERE trade_date < a.trade_date)) ylu
        FROM auction_daily a
        JOIN daily_bars b1 ON b1.trade_date=a.trade_date AND b1.code=a.code
        JOIN days d2 ON d2.trade_date = (SELECT min(trade_date) FROM days WHERE trade_date > a.trade_date)
        JOIN daily_bars b2 ON b2.trade_date=d2.trade_date AND b2.code=a.code
        WHERE a.trade_date BETWEEN ? AND ? AND a.gap_pct >= 2 AND b1.open >= 3
    """, (start, end))]
    ev3 = []
    for r in rows3:
        if not r['o1'] or not r['o2'] or not r['pc1']:
            continue
        lim = round(r['pc1'] * (1.2 if str(r['code']).startswith(('30', '68')) else 1.1), 2)
        if r['o1'] >= lim - 0.005:      # 一字开买不进
            continue
        r['ret'] = (r['o2'] / r['o1'] - 1) * 100 - COST
        ev3.append(r)
    L.append(f"\n路径 P3：全市场竞价签名(gap≥2%) → D开盘买 → D+1开盘卖。样本 {len(ev3)}，"
             f"无条件均值 {sum(e['ret'] for e in ev3)/len(ev3):+.2f}%\n")
    L.append(_tbl(ev3, lambda e: (
        'S1.温和高开+抬价+适度量' if (3 <= e['g'] <= 7 and (e['p'] or 0) > 0
                                and e['ar'] is not None and 0.005 <= e['ar'] <= 0.03) else None),
        'P3-S1'))
    L.append(_tbl(ev3, lambda e: (
        'S2.首板预备' if (2 <= e['g'] <= 6 and (e['p'] or 0) > 1
                       and (e['ar'] or 0) > 0.01 and not e['ylu']) else None), 'P3-S2'))
    L.append(_tbl(ev3, lambda e: ('S3.纯抬价' if (e['p'] or 0) > 1 else None), 'P3-S3'))
    # 理解用网格（描述性）
    def _grid(e):
        if e['p'] is None:
            return None
        a = 'A.抬价>1' if e['p'] > 1 else ('B.平稳' if e['p'] >= -1 else 'C.塌价')
        return a + '|' + ('g2-4' if e['g'] < 4 else 'g4-7' if e['g'] < 7 else 'g7+')
    L.append(_tbl(ev3, _grid, 'P3 网格: pull × gap'))
    conn.close()
    return '\n'.join(L)


if __name__ == '__main__':
    print(run())
