# -*- coding: utf-8 -*-
"""雷达共振候选 影子记账 —— 每天(仅启动期)把雷达的板块共振建仓候选写统一影子表 shadow,
   回填真实 D+1开→D+2开/D+3收/D+5收 收益, 按 共振/档位 统计 live 样本外胜率,
   用来验证回测的 87-94%(精英×共振) 在样本外站不站得住。
   纯记账, 不碰 v6.2/雷达交易逻辑、不实盘。
   2026-06-16: 记账已统一到 youzi/shadow/core.py(strategy='雷达'); 本模块只保留"候选计算", 写/回填/战绩全走 core。
用法:
  python -m youzi.rules.radar_shadow report [日期]   # 回填+记录+战绩(给计划任务)
  python -m youzi.rules.radar_shadow log|backfill|stats [日期]
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from datetime import datetime, timedelta
from collections import defaultdict

from youzi.db import get_conn
from youzi.rules.three_rules import _board, _v52_score, _stage
from youzi.rules.zhuli_radar import _sector_map, _flow_window
from youzi.shadow import core as _shadow

_STRAT = '雷达'


def _ensure():
    _shadow.ensure()


def _lim(c):
    return 19.5 if _board(c) in ('沪科创', '深创业') else 9.5


def log(date=None, ndays=5):
    """启动期才记: 雷达板块共振候选(动量Top10走强+连续大单+好板块非涨停, 标共振/档位)。"""
    _ensure()
    date = date or datetime.now().strftime('%Y-%m-%d')
    lo = (datetime.strptime(date, '%Y-%m-%d') - timedelta(days=130)).strftime('%Y-%m-%d')
    conn = get_conn()
    bars = defaultdict(list)
    for c, d, o, h, l, cl, pct, amt in conn.execute(
            "SELECT code,trade_date,open,high,low,close,pct_chg,amount FROM daily_bars WHERE trade_date<=? AND trade_date>=? ORDER BY trade_date",
            (date, lo)):
        bars[c].append({'date': d, 'open': o, 'high': h, 'low': l, 'close': cl, 'pct': pct or 0, 'amt': amt or 0})
    alld = sorted({b['date'] for cc in bars for b in bars[cc]})
    if len(alld) < ndays + 1:
        conn.close(); print("daily_bars 不足"); return 0
    last = alld[-1]
    stage = _stage(last)
    if stage != '启动':
        conn.close(); print(f"{last} 非启动({stage}) → 雷达不出候选, 影子不记"); return 0
    idx = {c: {b['date']: i for i, b in enumerate(bars[c])} for c in bars}
    window = alld[-ndays:]; prev = alld[-2]; prev2 = alld[-3]
    sec_of, name_of = _sector_map()
    flow = _flow_window(last, ndays)
    sbig = defaultdict(float); smom = defaultdict(list)
    for c, s in sec_of.items():
        f = sum(flow.get((c, d), (0, 0))[0] for d in window)
        if f:
            sbig[s] += f
        bd = idx.get(c, {})
        if last in bd and bd[last] >= 5:
            i = bd[last]; base = bars[c][i - 5]['close']
            if base:
                smom[s].append((bars[c][i]['close'] - base) / base * 100)
    mom_of = {s: sum(v) / len(v) for s, v in smom.items() if len(v) >= 5}
    rin = {s: r for r, (s, _) in enumerate(sorted(sbig.items(), key=lambda x: -x[1]))}
    rmo = {s: r for r, (s, _) in enumerate(sorted(mom_of.items(), key=lambda x: -x[1]))}
    cand_secs = {s for s, r in rmo.items() if r < 10 and sbig.get(s, 0) > 0}
    n = 0
    for c, s in sec_of.items():
        if s not in cand_secs or _board(c) not in ('深创业', '深主板', '沪科创'):
            continue
        if c not in idx or last not in idx[c]:
            continue
        i = idx[c][last]; b = bars[c]
        if b[i]['pct'] >= _lim(c):
            continue
        bt = flow.get((c, last), (0, 0))[0]; by = flow.get((c, prev), (0, 0))[0]; by2 = flow.get((c, prev2), (0, 0))[0]
        if not (bt > 5e7 and by > 2e7):
            continue
        bs = b[:i + 1][-70:]
        sc = _v52_score(bs, bt, flow.get((c, last), (0, 0))[1]) if len(bs) >= 35 else None
        score = None
        if sc:
            tot = sum(sc['scores'].values())
            tot = min(tot, sc['cap']) if sc['cap'] < 100 else tot
            score = min(100, tot)
        if bt > 1e8 and by > 2e7 and by2 > 2e7:
            tier = '持续'
        elif bt > 1e8 and score is not None and 65 <= score < 80:
            tier = '精英'
        elif bt > 1e8:
            tier = '高信'
        else:
            tier = '基础'
        reson = 1 if rin.get(s, 999) < 5 else 0
        _shadow.record(_STRAT, last, c, conn=conn, name=name_of.get(c, c), sector=s,
                       rule=('共振' if reson else '走强'), tier=tier, score=score,
                       big_net=bt, reson=reson, exit_rule='D2O')
        n += 1
    conn.commit(); conn.close()
    print(f"{last}(启动) 记录雷达共振影子候选 {n} 条")
    return n


def backfill():
    """回填到期候选 → 统一框架(D+1开买→各持有期, 雷达主口径D2O)。"""
    return _shadow.backfill()


def stats():
    """雷达战绩走统一框架(strategy='雷达'), 末尾补雷达专属的 走强/共振 对照 + in-sample 参照。"""
    _ensure()
    out = _shadow.stats(_STRAT)
    conn = get_conn()

    def wr(where='', params=()):
        r = conn.execute("SELECT COUNT(*),SUM(hit),AVG(ret) FROM shadow WHERE strategy=? AND status='filled' " + where,
                         (_STRAT,) + params).fetchone()
        return f"已结{r[0]}笔 胜率{(r[1] / r[0] * 100):.0f}% 均{r[2]:+.2f}%" if r[0] else "已结0笔"
    add = ["  ── 雷达专项 ──",
           f"  🔥共振(流入Top5∩动量Top10): {wr('AND reson=1')}",
           f"  仅走强(非共振): {wr('AND reson=0')}",
           "  (回测对照in-sample: 精英×共振93.8%/高信×共振87.5%/持续×共振89.5%; 上为live样本外, ≥30笔再下结论)"]
    conn.close()
    add_s = '\n'.join(add); print(add_s)
    return out + '\n' + add_s


def report(date=None, push=True):
    try:
        backfill()
    except Exception as e:
        print(f"回填失败: {str(e)[:80]}")
    try:
        log(date)
    except Exception as e:
        print(f"记录失败: {str(e)[:80]}")
    try:
        s = stats()
        if push and datetime.now().weekday() == 4:   # 周五推一次战绩
            from youzi.shadow.daily_report import _push
            _push(s)
    except Exception as e:
        print(f"战绩失败: {str(e)[:80]}")


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    push = '--no-push' not in sys.argv[1:]
    cmd = a[0] if a else 'report'
    d = a[1] if len(a) > 1 else None
    if cmd == 'log':
        log(d)
    elif cmd == 'backfill':
        backfill()
    elif cmd == 'stats':
        stats()
    else:
        report(d, push=push)


if __name__ == '__main__':
    main()
