# -*- coding: utf-8 -*-
"""甜区影子档 (sweet-spot shadow track) —— 只读验证回测发现的"最优候选"配置:
   「启动期 + 最高板≥5 + 当日大单净>1亿 + 好板块 + 非涨停」→ D+1开买 / D+2开卖。
   in-sample 回测(全市场/84天)=78.9%/+2.99%(n=71)。本模块每日(仅满足 启动 且 最高板≥5 时)
   把**全市场**符合条件的票记进统一影子表 shadow(strategy='甜区'), 攒 live 样本外,
   让数据将来自己判它 vs v6.2 谁更强。里程碑: 样本外≥30笔 / 胜率站上60%。

⚠ 完全独立、绝不影响 v6.2:
   - 只**读**复用 three_rules 的辅助函数/常量(_board/_stage/_limit_pct/R1_BIG_HI), 不改其任何逻辑;
   - 只写自己的 strategy='甜区' 影子行(v6.2/plan/哨兵都按 strategy='v6.2' 过滤, 看不到这些行);
   - 大单口径与 three_rules._l2_two_days 逐字一致(单笔≥100万净额, 深trans/沪ngts_tick);
   - 绝不实盘、绝不写主库。
用法: python -m youzi.rules.sweet_track [report|scan|backfill|stats] [日期] [--dry]
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from datetime import datetime

from youzi.db import get_conn
from youzi.micro.ch import query as ch_query
from youzi.rules.three_rules import _board, _stage, _limit_pct, R1_BIG_HI
from youzi.shadow import core as _shadow

_STRAT = '甜区'
GOOD = {'深创业', '深主板', '沪科创'}
HIGH_BOARD = 5          # 最高板≥5 才出手(回测: 启动+低板3-4=49.6%掷硬币, +高板≥5=69%起)


def _max_height(date):
    with get_conn() as c:
        r = c.execute("SELECT max_height FROM emotion_cycle_daily WHERE trade_date=?", (date,)).fetchone()
    if r and r['max_height'] is not None:
        return r['max_height']
    try:                                   # 表里没有(如当日未落库) → 现算兜底, 与 _stage 同源
        from youzi.emotion.cycle_dashboard import compute
        return compute(date, persist=False).get('max_height')
    except Exception:
        return None


def _allmarket_big(date):
    """全市场当日大单净额>1亿的票 {code: big}。口径=单笔≥100万净额, 与 _l2_two_days 完全一致。
    注: 用 substring(...) IN(...) 而非 LIKE '0%'(clickhouse_driver 的 % 会和参数替换冲突报错)。"""
    out = {}
    for tbl, P, V, extra in [
            ('trans', 'TradePrice', 'TradeVolume', "substring(SecurityID,1,1) IN ('0','3') AND "),
            ('ngts_tick', 'Price', 'Volume', "TickType='T' AND substring(SecurityID,1,1)='6' AND ")]:
        rows = ch_query(f"""
            SELECT SecurityID,
                   sumIf({P}*{V}, BuyNo>SellNo AND {P}*{V}>=1000000)
                     - sumIf({P}*{V}, BuyNo<SellNo AND {P}*{V}>=1000000) AS big
            FROM {tbl}
            WHERE {extra}TradeDate='{date}'
            GROUP BY SecurityID HAVING big > {R1_BIG_HI}
        """)
        for sid, big in rows:
            out[str(sid)[:6]] = float(big or 0)
    return out


def _pct_on(codes, date):
    """当日 pct_chg(用 daily_bars, 与回测同源), 用于剔涨停。"""
    pct = {}
    if not codes:
        return pct
    ph = ','.join('?' * len(codes))
    with get_conn() as c:
        for code, p in c.execute(
                f"SELECT code,pct_chg FROM daily_bars WHERE trade_date=? AND code IN ({ph})",
                [date] + list(codes)):
            pct[str(code)[:6]] = p or 0
    return pct


def scan(date=None, dry=False):
    date = date or datetime.now().strftime('%Y-%m-%d')
    stage = _stage(date)
    mh = _max_height(date)
    head = f"【甜区影子档 {date}】情绪={stage} 最高{mh}板"
    if stage != '启动' or (mh or 0) < HIGH_BOARD:
        print(head + f" → 不符门槛(需 启动 且 最高板≥{HIGH_BOARD}), 今日不记")
        return 0
    cand = {c: b for c, b in _allmarket_big(date).items() if _board(c) in GOOD}
    pct = _pct_on(list(cand), date)
    conn = None if dry else get_conn()
    if conn:
        _shadow.ensure()
    n = 0
    for code, big in sorted(cand.items(), key=lambda x: -x[1]):
        p = pct.get(code)
        if p is None or p >= _limit_pct(code):
            continue                       # 无当日线(停牌)或已涨停 → 次日买不到, 跳过
        if conn:
            _shadow.record(_STRAT, date, code, conn=conn, rule='SWEET', tier=_board(code),
                           big_net=big, pct_chg=p, board=_board(code), exit_rule='D2O')
        n += 1
    if conn:
        conn.commit(); conn.close()
    print(head + f" → 记录 {n} 条甜区候选(全市场·大单>1亿·好板块·非涨停)" + (" [dry]" if dry else ""))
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
