# -*- coding: utf-8 -*-
"""v6.2 全市场影子 (v6.2 原版逻辑 · 全市场) —— 只读验证。
   把 v6.2 的 R1/R2/R3 + 档位逻辑(2026-06-17 镜像自 three_rules.scan)原样搬到**全市场**跑,
   记进统一影子表 shadow(strategy='v6.2全'), 用来和实盘 v6.2(41自选池) 对比:
   "同一套逻辑, 池内 vs 全市场, 谁的样本外更强"。

⚠ 完全独立、绝不影响 v6.2:
   - 只**读**复用 three_rules 常量/辅助函数(_board/_stage/_limit_pct/_v52_score/各阈值), 不改其逻辑;
   - 只写自己的 strategy='v6.2全' 影子行(v6.2 plan/哨兵按 strategy='v6.2' 过滤, 看不到);
   - 大单/涨停/买卖口径与 three_rules 逐字一致; 绝不实盘、绝不写主库。
镜像保真度: R1/R2 与 v6.2 逐条一致; R3 用基础 v5.2 分数, **省略** v6.2 的"池内板块覆盖"加分
   (那是 41 池相对口径, 全市场无对应) → 本档 R3 略保守, 已注明。
用法: python -m youzi.rules.v62_market [report|scan|backfill|stats] [日期] [--dry]
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from datetime import datetime, timedelta
from collections import defaultdict

from youzi.db import get_conn
from youzi.micro.ch import query as ch_query
from youzi.rules.three_rules import (_board, _stage, _limit_pct, _v52_score,
                                     R1_BIG, R2_BIG, R2_PBIG, R3_LO, R3_HI, R1_BIG_HI,
                                     _WEAK_BIG_BOARDS, theme_resonance)
from youzi.shadow import core as _shadow

_STRAT = 'v6.2全'
GOOD = ('深创业', '深主板', '沪科创')


def _allmarket_l2(date):
    """全市场近几交易日大单净+当日总净 → {code:(big今, pbig昨, net今, pbig2前, has_today)}。
    口径与 three_rules._l2_two_days 完全一致(单笔≥100万净额, 深trans/沪ngts_tick)。"""
    per = defaultdict(list)   # code -> [(date, big, net), ...]
    for tbl, P, V, extra in [
            ('trans', 'TradePrice', 'TradeVolume', "substring(SecurityID,1,1) IN ('0','3') AND "),
            ('ngts_tick', 'Price', 'Volume', "TickType='T' AND substring(SecurityID,1,1)='6' AND ")]:
        for sid, d, big, net in ch_query(f"""
                SELECT SecurityID, toString(TradeDate),
                       sumIf({P}*{V}, BuyNo>SellNo AND {P}*{V}>=1000000)
                         - sumIf({P}*{V}, BuyNo<SellNo AND {P}*{V}>=1000000),
                       sumIf({P}*{V}, BuyNo>SellNo) - sumIf({P}*{V}, BuyNo<SellNo)
                FROM {tbl}
                WHERE {extra}TradeDate <= '{date}' AND TradeDate >= addDays(toDate('{date}'), -10)
                GROUP BY SecurityID, TradeDate"""):
            per[str(sid)[:6]].append((d, float(big or 0), float(net or 0)))
    out = {}
    for c, lst in per.items():
        lst.sort()
        has_today = bool(lst and lst[-1][0] == date)
        big = lst[-1][1] if has_today else 0.0
        net = lst[-1][2] if has_today else 0.0
        pbig = lst[-2][1] if len(lst) >= 2 else 0.0
        pbig2 = lst[-3][1] if len(lst) >= 3 else 0.0
        out[c] = (big, pbig, net, pbig2, has_today)
    return out


def _load_bars(date):
    """全市场截至 date 的K线 {code:[bar dict...]}(供 R3 评分+涨停判定)。"""
    lo = (datetime.strptime(date, '%Y-%m-%d') - timedelta(days=130)).strftime('%Y-%m-%d')
    bars = defaultdict(list)
    with get_conn() as c:
        for code, d, o, h, l, cl, pct, amt in c.execute(
                "SELECT code,trade_date,open,high,low,close,pct_chg,amount FROM daily_bars "
                "WHERE trade_date<=? AND trade_date>=? ORDER BY trade_date", (date, lo)):
            bars[str(code)[:6]].append({'date': d, 'open': o, 'high': h, 'low': l,
                                        'close': cl, 'pct': pct or 0, 'amt': amt or 0})
    return bars


def scan(date=None, dry=False):
    date = date or datetime.now().strftime('%Y-%m-%d')
    stage = _stage(date)
    reso, reso_pct, _ = theme_resonance(date)
    head = f"【v6.2全市场影子 {date}】情绪={stage} 主题{reso}({reso_pct:.0%})"
    if stage == '未知':
        print(head + " → 情绪未知, 全部静默"); return 0
    l2 = _allmarket_l2(date)
    bars = _load_bars(date)
    signals = []   # (rule, code, score, big, pbig, pbig2, net, pct)
    for code, bs in bars.items():
        if not bs or bs[-1]['date'] != date:
            continue
        pct = bs[-1]['pct']
        if pct >= _limit_pct(code):
            continue                       # 涨停剔除(板块感知)
        big, pbig, net, pbig2, has_today = l2.get(code, (0.0, 0.0, 0.0, 0.0, False))
        if not has_today:
            big = None; net = None         # 当日逐笔未到 → L2规则对该票静默
        # R1
        if stage == '启动' and big is not None and big > R1_BIG:
            signals.append(('R1', code, None, big, pbig, pbig2, pct))
        # R2
        if (stage not in ('退潮', '冰点') and big is not None
                and big > R2_BIG and (pbig or 0) > R2_PBIG and pct < 0):
            signals.append(('R2', code, None, big, pbig, pbig2, pct))
        # R3 (v5.2分数; 省略池内板块覆盖加分)
        if stage == '启动':
            sc = _v52_score(bs, big, net)
            if sc:
                total = sum(sc['scores'].values())
                if sc['cap'] < 100:
                    total = min(total, sc['cap'])
                total = min(100, total)
                if R3_LO <= total < R3_HI:
                    signals.append(('R3', code, total, big if big is not None else 0, pbig, pbig2, pct))
    if not signals:
        print(head + f" → 无信号(情绪={stage}{'非启动' if stage != '启动' else ''})"); return 0
    r3_codes = {s[1] for s in signals if s[0] == 'R3'}
    conn = None if dry else get_conn()
    if conn:
        _shadow.ensure()
    n = 0
    for rule, code, score, big, pbig, pbig2, pct in sorted(signals):
        bd = _board(code)
        hi = bool(big and big >= R1_BIG_HI and bd in GOOD)
        sustain = hi and (pbig or 0) > R1_BIG and (pbig2 or 0) > R1_BIG
        if bd in _WEAK_BIG_BOARDS and rule in ('R1', 'R2'):
            tier = '弱'
        elif sustain:
            tier = '持续'
        elif hi and code in r3_codes:
            tier = '精英'
        elif hi:
            tier = '高信'
        else:
            tier = '基础'
        # 全市场只跟踪可实操的高信档以上(大单>1亿好板块): 基础档(2000万-1亿)全市场上千/日、无法操作
        # 且已知稀释胜率(in-sample 68%); 弱档=沪主板死区。二者不记, 避免影子表膨胀+拖慢回填。
        if tier not in ('持续', '精英', '高信'):
            continue
        if conn:
            _shadow.record(_STRAT, date, code, conn=conn, rule=rule, tier=tier, stage=stage,
                           resonance=reso, score=score, big_net=big, pbig_net=pbig, pct_chg=pct,
                           board=bd, exit_rule='D3C' if rule == 'R2' else 'D2O')
        n += 1
    if conn:
        conn.commit(); conn.close()
    print(head + f" → 全市场命中 {len(signals)} 条, 记录其中高信档以上(大单>1亿) {n} 条"
          + "(基础/弱档全市场量大不记)" + (" [dry]" if dry else ""))
    return n


def backfill():
    return _shadow.backfill()


def stats():
    return _shadow.stats(_STRAT)


def report(date=None):
    try:
        backfill()
    except Exception as e:
        print(f"回填失败: {str(e)[:80]}")
    try:
        scan(date)
    except Exception as e:
        print(f"扫描失败: {str(e)[:80]}")
    try:
        stats()
    except Exception as e:
        print(f"战绩失败: {str(e)[:80]}")


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    dry = '--dry' in sys.argv
    cmd = a[0] if a else 'report'
    d = a[1] if len(a) > 1 else None
    if cmd == 'scan':
        scan(d, dry=dry)
    elif cmd == 'backfill':
        backfill()
    elif cmd == 'stats':
        stats()
    else:
        report(d)


if __name__ == '__main__':
    main()
