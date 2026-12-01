# -*- coding: utf-8 -*-
"""
④ 接力纪律红线 —— 系统真正能赢人类游资跟随者的地方：不带情绪地执行纪律。

散户跟游资亏钱，90% 死在"退潮了还在打""接最后一棒""高度板硬上"。
这里把这些教训写成硬规则。任何买入建议必须先过这道门。
"""
from youzi.config import DISCIPLINE as D


def check(candidate: dict, emotion_stage: str, portfolio: dict = None) -> dict:
    """
    返回 {'allow': bool, 'action': str, 'reason': str}。
    candidate: {code,name,board_num,leader_rank,seal_amount,...}
    emotion_stage: 来自 cycle_dashboard
    portfolio: {'total_ratio': 当前总仓位0-1, 'has': set(已持code)}（可选）
    """
    portfolio = portfolio or {}
    board = candidate.get('board_num', 1)
    rank = candidate.get('leader_rank', 99)

    # 红线1：退潮/冰点 一律空仓
    if emotion_stage in D['avoid_stages']:
        return {'allow': False, 'action': 'avoid',
                'reason': f"情绪{emotion_stage}→坚决空仓，不抢反弹"}

    # 红线2：高度板不接最后一棒
    if board > D['max_board_follow']:
        return {'allow': False, 'action': 'avoid',
                'reason': f"{board}板>跟随上限{D['max_board_follow']}板，高位接力=接盘"}

    # 红线3：高潮期只做龙一，且不追板（改低吸/半路）
    if emotion_stage == '高潮':
        if rank != 1:
            return {'allow': False, 'action': 'avoid',
                    'reason': "高潮期非龙一不碰（补涨股退潮先死）"}
        return {'allow': True, 'action': 'low_suck',
                'reason': "高潮期仅龙一、且只低吸不追板（防最后一棒）"}

    # 红线4：总仓位上限
    if portfolio.get('total_ratio', 0) >= D['position_max_total']:
        return {'allow': False, 'action': 'avoid',
                'reason': f"总仓位≥{D['position_max_total']:.0%}，禁开新仓"}

    # 红线5：已持有则不重复
    if candidate.get('code') in (portfolio.get('has') or set()):
        return {'allow': False, 'action': 'hold', 'reason': "已持有，按持仓纪律管理"}

    # 通过：启动/发酵 顺势，龙一优先
    action = 'relay_buy' if rank == 1 else 'low_suck'
    return {'allow': True, 'action': action,
            'reason': f"情绪{emotion_stage}顺势，{board}板龙{rank}，仓位≤{D['position_max_single']:.0%}，"
                      f"建仓即设{D['stop_loss_default']:.0%}止损"}


def stop_loss_price(entry: float) -> float:
    """给进场价配默认止损价（建仓即设止损，沿用主系统纪律）。"""
    return round(entry * (1 - D['stop_loss_default']), 2)
