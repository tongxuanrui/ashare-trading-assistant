# -*- coding: utf-8 -*-
"""
风险裁判 —— Phase1 实验的可落地产物：负向信号扫描器。

研究依据（2025-06~2026-06 全市场 15686 涨停事件 + 4.6万高开事件实测）：
  尾盘回封(14:30后)   → 次日开盘 -0.12% / 胜率43.6%（对照 +2.50%/67.7%）
  开板≥4次烂板        → 次日 +1.07%（对照从未开板 +2.81%）
  竞价塌价>3%(诱多)   → 当日开→收 -0.44%
  竞价爆量(>3%昨量)高开 → 当日开→收 -0.44% / 胜率39.9%
用法（童心在飞书听令执行）：
  python -m youzi.lab risk [日期]        # 盘后：监控池+持仓+全市场涨停池 负信号扫描
  python -m youzi.lab risk --morning     # 9:26后：先抓今日竞价，再出竞价负信号
"""
import logging
from youzi.db import get_conn, main_ro

logger = logging.getLogger('youzi.risk')


def _watch_universe():
    """监控池+持仓（主库只读）。失败则返回空（全市场模式仍工作）。"""
    pool = {}
    try:
        with main_ro() as c:
            for r in c.execute("SELECT code, name FROM watchlist WHERE is_active=1"):
                pool[str(r['code'])[:6]] = r['name']
            for r in c.execute("SELECT code, name FROM current_holdings"):
                pool[str(r['code'])[:6]] = (r['name'] or '') + '★持仓'
    except Exception as e:
        logger.info(f"读主库失败(忽略): {e}")
    return pool


def auction_warnings(gap_pct, pull_pct, auc_ratio):
    """Two independent checks. Percent changes use points, volume uses a ratio.

    Missing observations remain unknown. The text scanner lists only hits.
    """
    return {
        "price_fade": None if gap_pct is None or pull_pct is None else gap_pct > 2 and pull_pct < -3,
        "heavy_volume": None if gap_pct is None or auc_ratio is None else gap_pct > 2 and auc_ratio > .03,
    }


def scan(date: str, morning: bool = False) -> str:
    conn = get_conn()
    watch = _watch_universe()
    L = [f"【youzi风险裁判·{date}{'·竞价' if morning else '·盘后'}】",
         "(基于12.5个月全市场微观结构统计，负信号≠必跌，是概率劣势提示)", ""]

    # ---- 竞价负信号（morning/盘后都出）----
    rows = [dict(r) for r in conn.execute(
        "SELECT code, gap_pct, pull_pct, auc_ratio FROM auction_daily WHERE trade_date=?",
        (date,))]
    trap, blast = [], []
    for r in rows:
        in_watch = r['code'] in watch
        tag = f"{watch.get(r['code'], '')}({r['code']})" if in_watch else r['code']
        warnings = auction_warnings(r['gap_pct'], r['pull_pct'], r['auc_ratio'])
        if warnings['price_fade']:
            trap.append((in_watch, f"{tag} 高开{r['gap_pct']:+.1f}% 但9:20后虚拟价塌{r['pull_pct']:.1f}%"))
        if warnings['heavy_volume']:
            blast.append((in_watch, f"{tag} 高开{r['gap_pct']:+.1f}% 竞价爆量{r['auc_ratio']:.1%}昨量"))
    trap.sort(key=lambda x: not x[0]); blast.sort(key=lambda x: not x[0])
    if trap:
        L.append(f"⚠️ 竞价诱多（9:20前堆单9:20后撤，当日开→收均值-0.44%）: "
                 f"{len(trap)}只" + ("" if len(trap) <= 8 else "，仅列前8"))
        L += ["  - " + t for _, t in trap[:8]]
    if blast:
        wl = [t for w, t in blast if w]
        L.append(f"⚠️ 爆量高开（出货型承接，胜率39.9%）: {len(blast)}只全市场"
                 + (f"，监控池内: {'; '.join(wl)}" if wl else "，监控池内无"))
    if not trap and not blast:
        L.append("竞价负信号: 无")

    if not morning:
        # ---- 盘后封板负信号 ----
        rows = [dict(r) for r in conn.execute("""
            SELECT m.code, h.name, m.late_reseal, m.open_cnt, m.seal_decay, h.board_num
            FROM board_micro m LEFT JOIN limit_up_history h
              ON h.trade_date=m.trade_date AND h.code=m.code
            WHERE m.trade_date=?""", (date,))]
        bad = []
        for r in rows:
            flags = []
            if r['late_reseal']:
                flags.append("尾盘回封(次日均值-0.12%/胜率44%)")
            if (r['open_cnt'] or 0) >= 4:
                flags.append(f"烂板开{r['open_cnt']}次")
            if (r['seal_decay'] or 0) > 0.85:
                flags.append(f"封单撤剩{1-r['seal_decay']:.0%}")
            if flags:
                star = '★' if r['code'] in watch else ''
                bad.append(f"{star}{r['name'] or ''}({r['code']}) {r['board_num'] or 1}板: "
                           + '、'.join(flags))
        if bad:
            L.append("")
            L.append(f"🔻 今日涨停池负信号（明日竞价别接，持有的考虑竞价/早盘走）: {len(bad)}只")
            L += ["  - " + b for b in sorted(bad, key=lambda x: not x.startswith('★'))[:12]]
        else:
            L.append("\n今日涨停池负信号: 无")

        # 监控池/持仓今天涨停的，给封板质量
        mine = [dict(r) for r in conn.execute(f"""
            SELECT m.*, h.name FROM board_micro m
            LEFT JOIN limit_up_history h ON h.trade_date=m.trade_date AND h.code=m.code
            WHERE m.trade_date=? AND m.code IN ({','.join('?'*len(watch)) if watch else 'NULL'})
        """, [date] + list(watch))] if watch else []
        if mine:
            L.append("")
            L.append("📌 监控池/持仓今日涨停的封板体检:")
            for r in mine:
                q = ('一字' if r['yiziban'] else
                     '优质' if (not r['late_reseal'] and (r['open_cnt'] or 0) <= 1
                               and (r['seal_decay'] or 0) <= 0.5) else
                     '尾盘回封·弱' if r['late_reseal'] else '一般')
                L.append(f"  - {watch.get(r['code'],'')}({r['code']}) 封于{r['first_seal']} "
                         f"开板{r['open_cnt']}次 封单衰减{(r['seal_decay'] or 0):.0%} → {q}")
    conn.close()
    return '\n'.join(L)


def run(date: str = None, morning: bool = False):
    from datetime import datetime
    date = date or datetime.now().strftime('%Y-%m-%d')
    if morning:
        # 9:26 后先抓今日竞价（ClickHouse 实时摄入，竞价段已完整）
        try:
            from youzi.micro import auction
            n = auction.scan_day(date)
            print(f"(已抓取今日竞价因子 {n} 只)")
        except Exception as e:
            print(f"(今日竞价抓取失败: {str(e)[:100]})")
    print(scan(date, morning))
