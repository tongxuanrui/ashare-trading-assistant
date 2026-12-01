# -*- coding: utf-8 -*-
"""
① 情绪周期温度计 —— 游资一切决策的总开关。

回答的核心问题：**今天该不该出手？**
不靠玄学，靠可量化的市场情绪指标：连板高度、晋级率、炸板率、赚钱效应。
判定为白盒（带推理链），符合"五维白盒化"的既有偏好。

阶段：冰点 → 启动 → 发酵 → 高潮 → 退潮（循环）
  - 启动/发酵：可进攻（顺周期）
  - 高潮：亢奋，避免追最高板（接最后一棒风险）
  - 退潮/冰点：坚决空仓（散户跟游资亏钱 90% 死在这）
"""
import logging
from youzi.config import EMOTION, POOL
from youzi.data.sources import get_source
from youzi.data import limit_up_repo, ashare
from youzi.db import get_conn

logger = logging.getLogger('youzi.emotion')


def _to_dash(ymd: str) -> str:
    """'YYYYMMDD' → 'YYYY-MM-DD'。"""
    return f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}" if ymd and len(ymd) == 8 else ymd


def _prev_trade_date(date: str):
    """真·上一交易日 —— 复用 core 交易日历（自动避开周末/节假日），
    不再依赖 youzi.db 是否已有前一日数据，dashboard 可独立跑任意日期。"""
    try:
        from core.trade_calendar import get_prev_trade_day
        p = get_prev_trade_day(date.replace('-', ''))
        if p:
            return _to_dash(p)
    except Exception as e:
        logger.info(f"core.trade_calendar 不可用，回退查 youzi.db: {e}")
    conn = get_conn()
    row = conn.execute(
        "SELECT max(trade_date) d FROM limit_up_history WHERE trade_date < ?",
        (date,)).fetchone()
    conn.close()
    return row['d'] if row and row['d'] else None


def _yest_ups(prev_date: str, source):
    """昨日涨停列表：优先用已落库的历史，否则现拉。"""
    if not prev_date:
        return []
    y = limit_up_repo.get_ups_by_date(prev_date)   # 不带 promoted 过滤，缓存才真正生效
    if y:
        return y
    return source.get_limit_up_list(prev_date)


def classify_stage(m: dict):
    """白盒情绪阶段判定。返回 (stage, reasons[])。"""
    me = m.get('money_effect')
    pr = m.get('promotion_rate')
    br = m.get('break_rate') or 0
    mh = m.get('max_height') or 0
    lu = m.get('limit_up_count') or 0
    reasons = []

    # 数据不足（首日、无昨日数据）→ 不下结论
    if me is None or pr is None:
        reasons.append("缺昨日数据，晋级率/赚钱效应未知，暂不判定")
        return '数据不足', reasons

    # 冰点：涨停极少 + 赚钱效应负 + 无高度（最差，先判）
    if lu < EMOTION['ice_limit_up_max'] and me < 0 and mh <= 2:
        reasons.append(f"涨停仅{lu}家 + 赚钱效应{me:+.1%} + 最高{mh}板 → 冰点")
        return '冰点', reasons
    # 退潮：晋级率是游资情绪的脊梁 —— 晋级率崩塌=连板接力死，是首要退潮信号，
    #       不被中等炸板率/微正赚钱效应掩盖（自查修正：原逻辑误把6-10的晋级率12%读成"启动"）
    if pr <= EMOTION['promotion_weak']:
        reasons.append(f"晋级率{pr:.0%}≤{EMOTION['promotion_weak']:.0%} → 连板接力崩塌 → 退潮"
                       f"（炸板{br:.0%} 赚钱效应{me:+.1%}）")
        return '退潮', reasons
    # 高潮：高度板出现 + 赚钱效应强正（且晋级率未崩，已被上面拦截）
    if mh >= EMOTION['high_board_threshold'] and me > 0.02:
        reasons.append(f"最高{mh}板 + 赚钱效应{me:+.1%} → 情绪亢奋(慎追高板)")
        return '高潮', reasons
    # 发酵：晋级率强 + 连板成梯队
    if pr >= EMOTION['promotion_strong'] and mh >= 3:
        reasons.append(f"晋级率{pr:.0%}强 + 最高{mh}板 → 情绪发酵(可顺势)")
        return '发酵', reasons
    # 启动：赚钱效应转正 且 晋级率不弱（pr>退潮线，已隐含）
    if me >= EMOTION['money_effect_pos']:
        reasons.append(f"赚钱效应{me:+.1%}转正 + 晋级率{pr:.0%}不弱 → 启动")
        return '启动', reasons

    reasons.append("特征不明确，默认震荡")
    return '震荡', reasons


def compute(date: str, persist: bool = True) -> dict:
    """计算某交易日的情绪温度并(可选)落库。date 形如 '2026-06-10'。"""
    source = get_source()
    today = source.get_limit_up_list(date)
    # A股习性：剔除 ST/北交(规则不同)，只留游资情绪主线池，否则涨停家数/最高板/晋级率失真
    today = ashare.filter_pool(today, POOL['exclude_kechuang'])
    lu = len(today)

    # 熔断：当日无涨停数据 → 非交易日 / 盘中未收盘 / 数据源未配置。
    # 不硬算，否则会得到 涨停0家+晋级率0% → 被误判"退潮"（agent 在非交易日调用必踩）。
    if lu == 0:
        nodata = {
            'trade_date': date, 'limit_up_count': 0, 'limit_down_count': 0,
            'max_height': 0, 'conn_board_count': 0, 'first_board_count': 0,
            'promotion_rate': None, 'break_rate': 0.0, 'money_effect': None,
            'stage': '无数据',
            'reasons': '当日无涨停数据（非交易日 / 盘中未收盘 / TUSHARE_TOKEN 未配置）。'
                       '本工具是盘后(15:00后)工具，请在收盘后调用。',
        }
        return nodata

    max_h = max([(r.get('board_num') or 1) for r in today], default=0)
    conn_b = sum(1 for r in today if (r.get('board_num') or 1) >= 2)
    first_b = sum(1 for r in today if (r.get('board_num') or 1) == 1)
    # 真·炸板率 = 炸板数 / (涨停数 + 炸板数)，比"曾开板占比"更准
    zhaban = source.get_zhaban_count(date)
    break_rate = round(zhaban / (lu + zhaban), 3) if (lu + zhaban) else 0.0

    prev = _prev_trade_date(date)
    # 昨日池同样过滤，晋级率分子分母口径才一致
    yest = ashare.filter_pool(_yest_ups(prev, source), POOL['exclude_kechuang'])
    promotion_rate = money_effect = None
    if yest:
        today_codes = {r['code'] for r in today}
        yest_codes = {r['code'] for r in yest}
        # 连板晋级率（游资真定义）：昨日"连板股(≥2板)"今日仍涨停的比例。
        # 自查修正：原先用"全体涨停次日连板率"含大量首板，天然只有15-30%，
        #   会把正常盘误判退潮。健康市连板晋级率约40-60%，<30%才是退潮。
        yest_conn = [r for r in yest if (r.get('board_num') or 1) >= 2]
        if len(yest_conn) >= 3:
            adv = sum(1 for r in yest_conn if r['code'] in today_codes)
            promotion_rate = round(adv / len(yest_conn), 3)
        else:
            # 连板股太少 → 退用首板晋级率（昨日首板今日仍涨停）
            yest_first = [r for r in yest if (r.get('board_num') or 1) == 1]
            if yest_first:
                adv = sum(1 for r in yest_first if r['code'] in today_codes)
                promotion_rate = round(adv / len(yest_first), 3)
        # 赚钱效应：昨日涨停票今日平均涨幅
        pct = source.get_daily_pct(list(yest_codes), date)
        if pct:
            money_effect = round(sum(pct.values()) / len(pct) / 100, 4)  # 转成小数

    metrics = {
        'trade_date': date, 'limit_up_count': lu, 'limit_down_count': 0,
        'max_height': max_h, 'conn_board_count': conn_b, 'first_board_count': first_b,
        'promotion_rate': promotion_rate, 'break_rate': break_rate,
        'money_effect': money_effect,
    }
    stage, reasons = classify_stage(metrics)
    metrics['stage'] = stage
    metrics['reasons'] = ' | '.join(reasons)

    if persist:
        conn = get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO emotion_cycle_daily
            (trade_date, limit_up_count, limit_down_count, max_height, conn_board_count,
             first_board_count, promotion_rate, break_rate, money_effect, stage, reasons)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (date, lu, 0, max_h, conn_b, first_b, promotion_rate, break_rate,
              money_effect, stage, metrics['reasons']))
        conn.commit(); conn.close()
        # 顺手把今日涨停存进历史库，供次日回填与溢价模型
        limit_up_repo.save_limit_ups(date, today)

    return metrics


def render(metrics: dict) -> str:
    """渲染成一句话情绪播报。"""
    m = metrics
    pr = f"{m['promotion_rate']:.0%}" if m['promotion_rate'] is not None else "—"
    me = f"{m['money_effect']:+.1%}" if m['money_effect'] is not None else "—"
    return (f"【情绪温度·{m['trade_date']}】{m['stage']}\n"
            f"涨停{m['limit_up_count']}家 最高{m['max_height']}板 连板{m['conn_board_count']}家 | "
            f"晋级率{pr} 炸板率{m['break_rate']:.0%} 赚钱效应{me}\n"
            f"判据: {m['reasons']}")


if __name__ == '__main__':
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else '2026-06-10'
    print(render(compute(d, persist=False)))
