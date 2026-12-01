# -*- coding: utf-8 -*-
"""
youzi 统一入口。

用法（在 . 下）：
    python -m youzi.run init                 # 建 youzi.db
    python -m youzi.run dashboard 2026-06-10  # 看某日情绪温度
    python -m youzi.run fast 2026-06-10       # 快环：情绪→龙头→纪律→影子记录
    python -m youzi.run backfill 2026-06-10    # 回填该日涨停/影子的次日表现
    python -m youzi.run slow 2026-06-10        # 慢环：盘后接力预判(LLM,Phase2)
    python -m youzi.run report 2026-06-10      # 盘后游资视角复盘
    python -m youzi.run stats                  # 影子战绩
"""
import sys, os, argparse, logging

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')


def _default_date():
    """省略日期时默认"最近交易日"（含今天）。方便 agent 一句"跑复盘"。"""
    from datetime import datetime
    today = datetime.now().strftime('%Y%m%d')
    try:
        from core.trade_calendar import is_trade_day, get_prev_trade_day
        d = today if is_trade_day(today) else get_prev_trade_day(today)
    except Exception:
        d = today
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}"


def cmd_init(_):
    from youzi.db import init_db
    print("youzi.db 已初始化:", init_db())


def cmd_dashboard(a):
    from youzi.emotion import cycle_dashboard
    print(cycle_dashboard.render(cycle_dashboard.compute(a.date, persist=True)))


def cmd_fast(a):
    """快环：情绪→龙头卡位→纪律红线→影子记录。纯规则，不调 LLM。"""
    from youzi.emotion import cycle_dashboard
    from youzi.scanner import leader as L
    from youzi.discipline import guard
    from youzi.shadow import paper_log
    from youzi.data import limit_up_repo
    from youzi.data.sources import get_source
    from youzi.db import main_ro

    emo = cycle_dashboard.compute(a.date, persist=True)
    print(cycle_dashboard.render(emo)); print()

    ups = limit_up_repo.get_ups_by_date(a.date) or get_source().get_limit_up_list(a.date)
    by_theme = L.rank_by_theme(ups)
    L.save_snapshot(a.date, by_theme)
    leaders = L.leaders_only(by_theme)

    # 读持仓（只读主库）构造组合上下文
    portfolio = {'has': set(), 'total_ratio': 0.0}
    try:
        with main_ro() as c:
            portfolio['has'] = {r['code'] for r in c.execute("SELECT code FROM current_holdings")}
    except Exception as e:
        logging.info(f"读持仓失败(可忽略): {e}")

    logged = 0
    for r in leaders:
        verdict = guard.check(r, emo['stage'], portfolio)
        paper_log.log_signal(a.date, r['code'], r.get('name'), verdict['action'],
                             verdict['reason'], emo['stage'], r.get('leader_rank'))
        flag = '【可】' if verdict['allow'] else '【避】'
        print(f"{flag} {r.get('name')}({r['code']}) {r.get('board_num')}板"
              f"[{r.get('board_type','')}·{r.get('seal_quality','')}]龙{r.get('leader_rank')} "
              f"-> {verdict['action']}: {verdict['reason']}")
        logged += 1
    print(f"\n[影子模式] 已记录 {logged} 条信号到 shadow_signals（未实盘）")


def cmd_backfill(a):
    """用次日数据回填 a.date 那批的次日表现（涨停历史 + 影子信号）。"""
    from youzi.data.sources import get_source
    from youzi.data import limit_up_repo
    from youzi.shadow import paper_log
    # 用真交易日历取下一交易日（避免 naive +1 天把周五算到周六）
    try:
        from core.trade_calendar import get_next_trade_day
        nxt_ymd = get_next_trade_day(a.date.replace('-', ''))
    except Exception:
        from datetime import datetime, timedelta
        nxt_ymd = (datetime.strptime(a.date, '%Y-%m-%d') + timedelta(days=1)).strftime('%Y%m%d')
    if not nxt_ymd:
        print("无法确定下一交易日，跳过回填"); return
    nxt = f"{nxt_ymd[:4]}-{nxt_ymd[4:6]}-{nxt_ymd[6:8]}"
    src = get_source()
    ups = [r['code'] for r in limit_up_repo.query_history(limit=5000) if r['trade_date'] == a.date]
    next_pct = src.get_daily_pct(ups, nxt) if ups else {}
    next_limit = {r['code'] for r in src.get_limit_up_list(nxt)}
    n1 = limit_up_repo.backfill_next_day(a.date, next_pct, next_limit)
    paper_log.backfill_returns(a.date, next_pct)
    print(f"回填完成：涨停历史{n1}条，影子信号已更新（次日={nxt}）")


def cmd_slow(a):
    from youzi.emotion import cycle_dashboard
    from youzi.scanner import leader as L
    from youzi.data import lhb_repo, limit_up_repo
    from youzi.data.sources import get_source
    from youzi.model import relay_premium
    from youzi.research import next_relay
    emo = cycle_dashboard.compute(a.date, persist=False)
    ups = limit_up_repo.get_ups_by_date(a.date) or get_source().get_limit_up_list(a.date)
    leaders = L.leaders_only(L.rank_by_theme(ups))
    yz = lhb_repo.youzi_active(a.date)
    notes = [relay_premium.describe(board_num=b) for b in sorted({r.get('board_num') for r in leaders[:4]})]
    print(next_relay.predict(emo, leaders, yz, notes))


def cmd_report(a):
    from youzi.shadow import daily_report
    # --push 强制推飞书；不带则按 YOUZI_PUSH 配置
    daily_report.run(a.date, push=True if getattr(a, 'push', False) else None)


def cmd_stats(_):
    from youzi.shadow import paper_log
    print(paper_log.stats())


def main():
    p = argparse.ArgumentParser(prog='youzi.run')
    sub = p.add_subparsers(dest='cmd', required=True)
    for name, fn, needs_date in [
        ('init', cmd_init, False), ('dashboard', cmd_dashboard, True),
        ('fast', cmd_fast, True), ('backfill', cmd_backfill, True),
        ('slow', cmd_slow, True), ('report', cmd_report, True), ('stats', cmd_stats, False)]:
        sp = sub.add_parser(name)
        if needs_date:
            sp.add_argument('date', nargs='?', default=None, help='YYYY-MM-DD，省略=最近交易日')
        if name == 'report':
            sp.add_argument('--push', action='store_true', help='强制推送到飞书')
        sp.set_defaults(func=fn)
    args = p.parse_args()
    if hasattr(args, 'date') and args.date is None:
        args.date = _default_date()
        logging.info(f"未指定日期，默认最近交易日 {args.date}")
    args.func(args)


if __name__ == '__main__':
    main()
