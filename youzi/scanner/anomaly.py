# -*- coding: utf-8 -*-
"""
② 全市场异动扫描 —— 扔掉 17 只固定自选池，让票自己跳出来。

游资盯的是全市场涨速/封单/量比异动，不是预设的自选股。
⚠️ 盘中异动需"实时全市场"数据源（rt_k 轮询涨速 / 问财），当前数据源留桩。
   骨架已就位：接上实时源即可跑。
"""
import logging
from youzi.data.sources import get_source

logger = logging.getLogger('youzi.scanner.anomaly')

SPEED_THRESHOLD = 3.0      # 涨速阈值(%/分钟级)，可调
VOL_RATIO_THRESHOLD = 2.0  # 量比阈值


def scan() -> list:
    """扫全市场异动，返回按强度排序的候选 [{code,name,speed,vol_ratio,...}]。"""
    source = get_source()
    raw = source.get_market_anomaly()    # 当前返回 []（待接实时源）
    if not raw:
        logger.info("异动扫描：实时源未接入（Phase1 待办），本次空。")
        return []
    hits = [r for r in raw
            if r.get('speed', 0) >= SPEED_THRESHOLD or r.get('vol_ratio', 0) >= VOL_RATIO_THRESHOLD]
    hits.sort(key=lambda x: (x.get('speed', 0), x.get('vol_ratio', 0)), reverse=True)
    return hits


# Phase1 接入指引（实现时删除本注释）：
#   1) 实时源 get_market_anomaly() 用 tushare rt_k 轮询全市场，算 涨速=近1分钟涨幅、量比；
#      或接同花顺问财"涨速榜"。
#   2) 已选出的重点票，再用主库 l2_* 表(仅20只覆盖)做盘口确认（封单/大单）。
#   3) 输出喂给 leader.rank_by_theme 做卡位，再过 discipline.guard。
