# -*- coding: utf-8 -*-
"""
接力溢价概率模型（打折版打板）—— 不抢板，用历史统计回答："这种位置，明天接力的期望是多少？"

游资的打板=赌明日溢价。散户拼不过封板速度，但可以用统计把"打板直觉"量化成
"历史上同样位置（X板/某题材）的晋级率和次日平均溢价"，用于低吸/半路的时机判断。

数据来源：youzi.db.limit_up_history（需先 backfill 次日表现）。样本不足时如实说"不够"。
"""
from youzi.data import limit_up_repo

MIN_SAMPLE = 20   # 样本<20 不下结论（呼应主系统"禁止小样本武断"）


def estimate(board_num: int = None, theme: str = None) -> dict:
    """估计某位置的接力期望。返回晋级率、次日平均/中位溢价、样本量。"""
    rows = limit_up_repo.query_history(board_num=board_num, theme=theme, limit=2000)
    n = len(rows)
    if n < MIN_SAMPLE:
        return {'enough': False, 'n': n,
                'note': f"样本{n}<{MIN_SAMPLE}，不足以统计，不下结论"}

    promoted = [r for r in rows if r.get('promoted') == 1]
    closes = [r['next_day_close'] for r in rows if r.get('next_day_close') is not None]
    closes.sort()
    promotion_rate = round(len(promoted) / n, 3)
    avg_prem = round(sum(closes) / len(closes), 2) if closes else None
    med_prem = round(closes[len(closes) // 2], 2) if closes else None
    win_rate = round(sum(1 for c in closes if c > 0) / len(closes), 3) if closes else None

    return {
        'enough': True, 'n': n,
        'board_num': board_num, 'theme': theme,
        'promotion_rate': promotion_rate,   # 次日再涨停概率
        'avg_premium': avg_prem,            # 次日收盘平均溢价(%)
        'median_premium': med_prem,
        'win_rate': win_rate,               # 次日收正概率
        'note': f"基于{n}个历史样本",
    }


def describe(board_num: int = None, theme: str = None) -> str:
    e = estimate(board_num, theme)
    if not e['enough']:
        return f"【接力期望】{e['note']}"
    return (f"【接力期望·{board_num}板"
            f"{('/'+theme) if theme else ''}】晋级率{e['promotion_rate']:.0%} "
            f"次日均溢价{e['avg_premium']:+.1f}% 胜率{e['win_rate']:.0%}（n={e['n']}）")
