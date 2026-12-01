# -*- coding: utf-8 -*-
"""每日盘后数据刷新 —— youzi 数据层的"心跳"。
把当日 emotion_cycle_daily + limit_up_history(compute persist) 和 daily_bars(backfill) 刷到最新,
供早间播报/盘后扫描/哨兵用新鲜数据。数据从实时 tushare 源拉, 能自愈(只要它每天被调到)。
盘后跑(数据源就绪后)。用法: python -m youzi.rules.data_refresh [日期]
"""
import sys
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from datetime import datetime


def refresh(date=None):
    date = date or datetime.now().strftime('%Y-%m-%d')
    print(f"[youzi 数据刷新 {date}]")
    ok = True
    try:
        from youzi.emotion import cycle_dashboard
        r = cycle_dashboard.compute(date, persist=True)
        st = r.get('stage')
        if st == '无数据':
            print(f"  情绪/涨停: 当日无涨停数据(非交易日/盘中未收/源未就绪) → 跳过, 不覆盖")
        else:
            print(f"  情绪/涨停: stage={st} 涨停{r.get('limit_up_count')}家 最高{r.get('max_height')}板 "
                  f"(emotion_cycle_daily + limit_up_history 已刷)")
    except Exception as e:
        ok = False
        print(f"  compute 失败: {str(e)[:90]}")
    try:
        from youzi.history import backfill
        n = backfill.backfill_daily_bars(date)
        print(f"  daily_bars: 写入/更新 {n} 行")
        if not n:
            print("  (daily_bars 0 行 → 当日源未就绪, 稍后会被下次刷新补上)")
    except Exception as e:
        ok = False
        print(f"  daily_bars 失败: {str(e)[:90]}")
    print(f"  刷新{'完成' if ok else '部分失败(见上)'}")
    return ok


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('-')]
    refresh(args[0] if args else None)


if __name__ == '__main__':
    main()
