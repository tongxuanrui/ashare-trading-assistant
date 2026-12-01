# -*- coding: utf-8 -*-
"""全市场主力共振雷达 —— 每天盘后扫全市场, 找"主力大单净流入 + 板块已走强"的共振板块 + 好板块连续大单候选票。

验证依据(2026-06-15 回测, 全市场15启动日):
  板块动量Top10(板块走强) → 次日80.3%/+3.29%; 流入Top5 ∩ 动量Top10(共振) → 87.5%/+3.91%。
  ❌ 反向教训(已验证证伪, 勿用): "悄悄建仓=买没涨板块(mom<5)"=66.7% 比不过滤还低; 龙头/反欺诈同理。
  → 铁律: 追"主力流入 + 板块已走强"的确认强势, 不埋伏滞涨板块。
定位: 情报雷达, 给 v6.2 当全市场埋伏名单, 不碰 v6.2 交易逻辑、不实盘。小单/整体净仅信息展示, 不筛票(反欺诈经回测证伪)。
数据: ClickHouse(逐笔实时, 沪深分表) + youzi.db daily_bars + tushare stock_basic。
用法: python -m youzi.rules.zhuli_radar [日期] [--no-push]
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
from youzi.rules.three_rules import _board

_BIG = 1_000_000


def _lim(c):
    return 19.5 if _board(c) in ('沪科创', '深创业') else 9.5


def _sector_map():
    from core.tushare_proxy import get_proxy
    df = get_proxy().stock_basic(exchange='', list_status='L', fields='ts_code,name,industry')
    sec, nm = {}, {}
    for _, r in df.iterrows():
        c = r['ts_code'][:6]
        sec[c] = r['industry'] or '其他'
        nm[c] = r['name']
    return sec, nm


def _flow_window(date, ndays):
    """ClickHouse: 近ndays交易日 每股每日 (大单净, 整体净)。{(code,date): (big, net)}。"""
    out = {}
    start = (datetime.strptime(date, '%Y-%m-%d') - timedelta(days=ndays + 6)).strftime('%Y-%m-%d')
    for tbl, P, V, extra in [('trans', 'TradePrice', 'TradeVolume', ''),
                             ('ngts_tick', 'Price', 'Volume', "TickType='T' AND ")]:
        for sid, d, big, net in ch_query(f"""
            SELECT SecurityID, toString(TradeDate),
                   sumIf({P}*{V}, BuyNo>SellNo AND {P}*{V}>={_BIG})
                     - sumIf({P}*{V}, BuyNo<SellNo AND {P}*{V}>={_BIG}),
                   sumIf({P}*{V}, BuyNo>SellNo) - sumIf({P}*{V}, BuyNo<SellNo)
            FROM {tbl}
            WHERE {extra}TradeDate>'{start}' AND TradeDate<='{date}'
            GROUP BY SecurityID, TradeDate"""):
            out[(str(sid)[:6], str(d)[:10])] = (float(big or 0), float(net or 0))
    return out


def _micro(big, net, pct):
    """小单结构标签(仅信息, 回测证实不可用于筛票)。"""
    small = net - big
    if small >= 0:
        return '大单+小单共买'
    return '价跌主力吃' if pct < -1 else '主力承接抛压'


def radar(date=None, push=True, ndays=5):
    date = date or datetime.now().strftime('%Y-%m-%d')
    conn = get_conn()
    lo = (datetime.strptime(date, '%Y-%m-%d') - timedelta(days=ndays + 14)).strftime('%Y-%m-%d')
    bars = defaultdict(dict)
    for c, d, cl, pct in conn.execute(
            "SELECT code,trade_date,close,pct_chg FROM daily_bars WHERE trade_date<=? AND trade_date>=? ORDER BY trade_date",
            (date, lo)):
        bars[c][d] = (cl, pct or 0)
    conn.close()
    alld = sorted({d for c in bars for d in bars[c]})
    if len(alld) < ndays + 1:
        print("雷达: daily_bars 数据不足"); return ''
    last = alld[-1]
    window = alld[-ndays:]
    try:
        from youzi.rules.three_rules import _stage
        stage = _stage(last)
    except Exception:
        stage = '未知'
    try:
        sec_of, name_of = _sector_map()
    except Exception as e:
        print(f"雷达: 行业映射失败 {str(e)[:60]}"); return ''
    try:
        flow = _flow_window(last, ndays)
    except Exception as e:
        print(f"雷达: ClickHouse 失败 {str(e)[:60]}"); return ''

    # 板块聚合: 近ndays累计 大单净流入 + 整体净 + ndays动量 + 当日涨停
    sbig = defaultdict(float); snet = defaultdict(float); smom = defaultdict(list); slu = defaultdict(int)
    for c, s in sec_of.items():
        fb = sum(flow.get((c, d), (0, 0))[0] for d in window)
        fn = sum(flow.get((c, d), (0, 0))[1] for d in window)
        if fb or fn:
            sbig[s] += fb; snet[s] += fn
        bd = bars.get(c, {})
        if last in bd:
            ds = sorted(bd)
            if len(ds) > ndays and ds[-1] == last:
                base = bd[ds[-1 - ndays]][0]
                if base:
                    smom[s].append((bd[last][0] - base) / base * 100)
            if bd[last][1] >= _lim(c):
                slu[s] += 1
    mom_of = {s: sum(v) / len(v) for s, v in smom.items() if len(v) >= 5}
    rank_in = {s: r for r, (s, _) in enumerate(sorted(sbig.items(), key=lambda x: -x[1]))}      # 主力大单净流入排名
    rank_mo = {s: r for r, (s, _) in enumerate(sorted(mom_of.items(), key=lambda x: -x[1]))}    # 5日动量排名
    # 验证最优: 候选板块 = 动量Top10(板块走强); 其中也在流入Top5的=共振🔥(回测87.5%)
    cand_secs = {s for s, r in rank_mo.items() if r < 10 and sbig.get(s, 0) > 0}

    GOOD = {'深创业', '深主板', '沪科创'}
    prev = window[-2] if len(window) >= 2 else last
    cand = []
    for c, s in sec_of.items():
        if s not in cand_secs or _board(c) not in GOOD:
            continue
        bd = bars.get(c, {})
        if last not in bd or bd[last][1] >= _lim(c):
            continue
        bt, nt = flow.get((c, last), (0, 0))
        by = flow.get((c, prev), (0, 0))[0]
        if bt > 5e7 and by > 2e7:   # 连续大单买
            reson = rank_in.get(s, 999) < 5    # 板块也在主力流入Top5 = 共振
            cand.append((reson, bt / 1e7, s, name_of.get(c, c), c, (nt - bt) / 1e7, bd[last][1], _micro(bt, nt, bd[last][1])))
    cand.sort(key=lambda x: (not x[0], -x[1]))   # 共振优先, 再按今日大单

    L = [f"【全市场主力共振雷达 {last}】情绪={stage} | 近{ndays}日(主力流入+板块走强)"]
    if stage != '启动':
        L.append(f"⚠️ 当前非启动期({stage})——雷达候选【仅启动期有效】(回测: 启动79.7% vs 非启动43%)! 强烈建议观望, 下列仅作主力动向参考、勿当买入信号")
    L.append("🔥 主力流入+板块走强 共振板块(流入Top5∩动量Top10, 回测87.5%):")
    prime = [s for s in rank_mo if rank_mo[s] < 10 and rank_in.get(s, 999) < 5]
    prime.sort(key=lambda s: -sbig.get(s, 0))
    if prime:
        for s in prime[:6]:
            L.append(f"  {s}: 主力净买{sbig[s]/1e8:+.1f}亿 5日{mom_of.get(s,0):+.1f}% 涨停{slu.get(s,0)}")
    else:
        L.append("  (今日无 流入Top5∩动量Top10 的共振板块)")
    L.append("📈 板块走强Top(动量Top10, 选股范围):")
    strong = sorted(mom_of.items(), key=lambda x: -x[1])[:6]
    for s, m in strong:
        rmk = ' 🔥主力共振' if rank_in.get(s, 999) < 5 else ''
        L.append(f"  {s}: 5日{m:+.1f}% 主力净{sbig.get(s,0)/1e8:+.1f}亿 涨停{slu.get(s,0)}{rmk}")
    out_sec = [(s, fb) for s, fb in sorted(sbig.items(), key=lambda x: x[1])[:3] if fb < 0]
    if out_sec:
        L.append("🚨 主力大单净流出(回避):")
        for s, fb in out_sec:
            L.append(f"  {s}: 主力净{fb/1e8:+.1f}亿 5日{mom_of.get(s,0):+.1f}%")
    if stage == '启动':   # 硬门槛: 只在启动期出建仓候选(回测启动79.7% vs 非启动43%)
        L.append("🎯 建仓候选(启动期·走强板块·好板块·连续大单·非涨停, 🔥=主力共振):")
        for reson, bt, s, nm, c, sm, pct, micro in cand[:12]:
            L.append(f"  {'🔥' if reson else '·'}[{s}]{nm}({c}) 大单今{bt:+.0f}/小单{sm:+.0f}千万 涨{pct:+.1f}% ({micro})")
        if not cand:
            L.append("  (启动期·但走强板块内暂无连续大单建仓票)")
    else:
        L.append(f"🚫 非启动期({stage})·雷达不出建仓候选、空仓观望(候选仅启动期有效)。上方板块仅供观察主力动向, 勿当买入信号。")
    L.append("⚠️情报雷达·非交易信号; 大单含ETF/机构非纯游资; 小单仅供参考(反欺诈/悄悄低动量经回测证伪已移除); 配合情绪/共振用")
    msg = '\n'.join(L)
    print(msg)
    if push:
        try:
            from youzi.shadow.daily_report import _push
            print(f"\n(雷达已推飞书: {_push(msg)})")
        except Exception as e:
            print(f"\n(雷达推送失败: {str(e)[:60]})")
    return msg


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('-')]
    push = '--no-push' not in sys.argv
    radar(args[0] if args else None, push=push)


if __name__ == '__main__':
    main()
