# -*- coding: utf-8 -*-
"""
③ 龙头卡位 —— 题材爆发时，卡位最强那只(龙一)，不碰跟风补涨。

游资的龙头标准 ≠ 技术分高，而是：连板地位 > 封单强度 > 启动够早 > 开板够少。
接力溢价：龙一 >> 龙二龙三。选错位置=接盘。
"""
from youzi.config import LEADER, POOL
from youzi.db import get_conn
from youzi.data import ashare


def _score(r: dict) -> float:
    """卡位综合分（越高越强）。白盒可解释。"""
    board = r.get('board_num', 1)
    seal = r.get('seal_amount', 0) or 0
    opens = r.get('open_times', 0) or 0
    ft = (r.get('first_time') or '99:99:99')
    s = 0.0
    s += board * 10                                  # 连板地位：每板+10
    s += min(seal / 1e8, 5) * 4                       # 封单：每亿+4，封顶5亿
    s -= opens * 3                                    # 每次开板 -3（封不住=弱）
    s += 3 if ft <= '09:35:00' else 0                 # 早盘秒板 +3
    if seal < LEADER['min_seal_amount']:
        s -= 5                                        # 封单<1000万 弱龙头降级
    return round(s, 2)


def rank_by_theme(limit_ups: list) -> dict:
    """把当日涨停按题材分组排名。返回 {theme: [按强度降序的票...]}。
    先按 A股习性剔除 ST/北交，并给每只打板制/封板质量标签。"""
    limit_ups = ashare.filter_pool(limit_ups, POOL['exclude_kechuang'])
    by_theme = {}
    for r in limit_ups:
        r = ashare.tag(dict(r))          # 补 board_type / limit_pct / seal_quality
        theme = r.get('theme') or '其他'
        r['score'] = _score(r)
        by_theme.setdefault(theme, []).append(r)
    for theme, lst in by_theme.items():
        lst.sort(key=lambda x: x['score'], reverse=True)
        for i, x in enumerate(lst, 1):
            x['leader_rank'] = i
    return by_theme


def save_snapshot(trade_date: str, by_theme: dict):
    conn = get_conn()
    for theme, lst in by_theme.items():
        for r in lst:
            conn.execute("""
                INSERT OR REPLACE INTO leader_snapshot
                (trade_date, theme, code, name, leader_rank, board_num, seal_amount, score)
                VALUES (?,?,?,?,?,?,?,?)
            """, (trade_date, theme, r['code'], r.get('name'), r['leader_rank'],
                  r.get('board_num', 1), r.get('seal_amount', 0), r['score']))
    conn.commit(); conn.close()


def leaders_only(by_theme: dict) -> list:
    """每个题材的龙一汇总（卡位首选池）。"""
    out = [lst[0] for lst in by_theme.values() if lst]
    out.sort(key=lambda x: x['score'], reverse=True)
    return out
