# -*- coding: utf-8 -*-
"""
历史回填 —— 用 tushare 高速代理(500次/分)把情绪周期/涨停史/日线一次性补齐。

每个交易日 3 次 API：daily 全市场 + limit_list_d(U) + limit_list_d(Z)。
情绪指标公式与 emotion/cycle_dashboard 完全一致（直接复用 classify_stage），
保证回填出的 stage 和线上逐日跑的 stage 同源可比。
"""
import json
import logging
import time

from youzi.db import get_conn
from youzi.data import ashare
from youzi.config import POOL
from youzi.emotion.cycle_dashboard import classify_stage
from youzi import schema_ext

logger = logging.getLogger('youzi.history')


from youzi.history.proxy_client import call as _px


def _dash(ymd) -> str:
    s = str(ymd)[:10]
    if '-' in s:
        return s[:10]
    s = s.replace('-', '')[:8]
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def trade_days(start='2026-01-05', end=None) -> list:
    """交易日列表（YYYY-MM-DD 升序）。"""
    from datetime import datetime
    end = end or datetime.now().strftime('%Y-%m-%d')
    df = _px('trade_cal', exchange='SSE', start_date=start.replace('-', ''),
             end_date=end.replace('-', ''), is_open='1')
    if df.empty:
        return []
    return sorted(_dash(d) for d in df['cal_date'].tolist())


def backfill_daily_bars(date: str) -> int:
    """全市场日线 → daily_bars。返回行数。"""
    df = _px('daily', trade_date=date.replace('-', ''))
    if df.empty:
        return 0
    conn = get_conn()
    rows = []
    for r in df.itertuples(index=False):
        code = str(r.ts_code)[:6]
        rows.append((date, code, float(r.open or 0), float(r.high or 0),
                     float(r.low or 0), float(r.close or 0),
                     float(r.pre_close or 0), float(r.pct_chg or 0),
                     float(r.vol or 0), float(r.amount or 0)))
    conn.executemany("""INSERT OR REPLACE INTO daily_bars
        (trade_date,code,open,high,low,close,pre_close,pct_chg,vol,amount)
        VALUES (?,?,?,?,?,?,?,?,?,?)""", rows)
    conn.commit(); conn.close()
    return len(rows)


def _num(v, cast=float, default=0):
    try:
        x = cast(v)
        return default if x != x else x      # NaN 防御
    except (TypeError, ValueError):
        return default


def _limit_list(date: str, limit_type: str) -> list:
    df = _px('limit_list_d', trade_date=date.replace('-', ''), limit_type=limit_type)
    out = []
    if df.empty:
        return out
    for r in df.itertuples(index=False):
        out.append({
            'code': str(r.ts_code)[:6],
            'name': str(getattr(r, 'name', '') or ''),
            'board_num': int(_num(getattr(r, 'limit_times', 1), float, 1) or 1),
            'seal_amount': _num(getattr(r, 'fd_amount', 0)),
            'first_time': str(getattr(r, 'first_time', '') or ''),
            'open_times': int(_num(getattr(r, 'open_times', 0), float, 0)),
            'pct_chg': _num(getattr(r, 'pct_chg', 0)),
            'theme': str(getattr(r, 'industry', '') or ''),
        })
    return out


def backfill_one_day(date: str, prev_date: str | None) -> dict:
    """回填单日：涨停池+炸板池+情绪指标。prev_date 为 None 时晋级率/赚钱效应置空。"""
    ups_raw = _limit_list(date, 'U')
    breaks = _limit_list(date, 'Z')
    ups = ashare.filter_pool(ups_raw, POOL['exclude_kechuang'])

    conn = get_conn()
    # 涨停史
    for r in ups:
        conn.execute("""INSERT OR REPLACE INTO limit_up_history
            (trade_date,code,name,board_num,seal_amount,first_time,open_times,theme,pct_chg)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (date, r['code'], r['name'], r['board_num'], r['seal_amount'],
             r['first_time'], r['open_times'], r['theme'], r['pct_chg']))
    # 炸板池（同样过滤）
    for r in ashare.filter_pool(breaks, POOL['exclude_kechuang']):
        conn.execute("""INSERT OR REPLACE INTO break_board_history
            (trade_date,code,name,pct_chg,open_times,first_time,theme)
            VALUES (?,?,?,?,?,?,?)""",
            (date, r['code'], r['name'], r['pct_chg'], r['open_times'],
             r['first_time'], r['theme']))

    lu = len(ups)
    zb = len(ashare.filter_pool(breaks, POOL['exclude_kechuang']))
    max_h = max([(r.get('board_num') or 1) for r in ups], default=0)
    conn_b = sum(1 for r in ups if (r.get('board_num') or 1) >= 2)
    first_b = sum(1 for r in ups if (r.get('board_num') or 1) == 1)
    break_rate = round(zb / (lu + zb), 3) if (lu + zb) else 0.0

    promotion_rate = money_effect = None
    if prev_date:
        yest = [dict(r) for r in conn.execute(
            "SELECT code, board_num FROM limit_up_history WHERE trade_date=?", (prev_date,))]
        if yest:
            today_codes = {r['code'] for r in ups}
            # 连板晋级率（与 cycle_dashboard 同公式）
            yest_conn = [r for r in yest if (r['board_num'] or 1) >= 2]
            if len(yest_conn) >= 3:
                adv = sum(1 for r in yest_conn if r['code'] in today_codes)
                promotion_rate = round(adv / len(yest_conn), 3)
            else:
                yest_first = [r for r in yest if (r['board_num'] or 1) == 1]
                if yest_first:
                    adv = sum(1 for r in yest_first if r['code'] in today_codes)
                    promotion_rate = round(adv / len(yest_first), 3)
            # 赚钱效应：昨日涨停票今日平均涨幅（从 daily_bars 取，不额外耗 API）
            yc = [r['code'] for r in yest]
            qmarks = ','.join('?' * len(yc))
            pct = [r[0] for r in conn.execute(
                f"SELECT pct_chg FROM daily_bars WHERE trade_date=? AND code IN ({qmarks})",
                [date] + yc)]
            if pct:
                money_effect = round(sum(pct) / len(pct) / 100, 4)

    m = {'limit_up_count': lu, 'promotion_rate': promotion_rate,
         'break_rate': break_rate, 'max_height': max_h, 'money_effect': money_effect}
    stage, reasons = classify_stage(m)
    conn.execute("""INSERT OR REPLACE INTO emotion_cycle_daily
        (trade_date,limit_up_count,limit_down_count,max_height,conn_board_count,
         first_board_count,promotion_rate,break_rate,money_effect,stage,reasons)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (date, lu, 0, max_h, conn_b, first_b, promotion_rate, break_rate,
         money_effect, stage, ' | '.join(reasons)))

    # 回填 prev_date 涨停股的次日表现（用今日 daily_bars）
    if prev_date:
        today_up_codes = {r['code'] for r in ups}
        prows = [dict(r) for r in conn.execute(
            "SELECT code FROM limit_up_history WHERE trade_date=?", (prev_date,))]
        for r in prows:
            b = conn.execute(
                "SELECT open,high,close,pre_close FROM daily_bars WHERE trade_date=? AND code=?",
                (date, r['code'])).fetchone()
            if not b or not b['pre_close']:
                continue
            pc = b['pre_close']
            conn.execute("""UPDATE limit_up_history SET
                next_day_open=?, next_day_high=?, next_day_close=?, promoted=?
                WHERE trade_date=? AND code=?""",
                (round((b['open'] / pc - 1) * 100, 2),
                 round((b['high'] / pc - 1) * 100, 2),
                 round((b['close'] / pc - 1) * 100, 2),
                 1 if r['code'] in today_up_codes else 0,
                 prev_date, r['code']))

    conn.commit(); conn.close()
    return {'date': date, 'ups': lu, 'breaks': zb, 'stage': stage,
            'promotion': promotion_rate, 'money_effect': money_effect}


def run(start='2026-01-06', end=None, skip_existing=True):
    """主入口：按日回填（断点续跑：已有日跳过；上次最后一日重算以补次日回填）。"""
    schema_ext.ensure()
    days = trade_days(start=start, end=end)
    conn = get_conn()
    have_emo = {r[0] for r in conn.execute("SELECT trade_date FROM emotion_cycle_daily")}
    have_bar = {r[0] for r in conn.execute("SELECT DISTINCT trade_date FROM daily_bars")}
    conn.close()
    # 上次回填的最后一日：它的涨停股 next_day_* 还没回填，必须连同下一日重算
    redo_from = max(have_emo) if have_emo else None

    t0 = time.time()
    prev = None
    for i, d in enumerate(days):
        if d not in have_bar:
            n = backfill_daily_bars(d)
            logger.info(f"daily_bars {d}: {n} 行")
        if d >= start:
            need = (not skip_existing) or (d not in have_emo) or (redo_from and d >= redo_from)
            if need:
                info = backfill_one_day(d, prev)
                print(f"[{i+1}/{len(days)}] {info['date']} 涨停{info['ups']} 炸板{info['breaks']} "
                      f"晋级{info['promotion']} 赚钱{info['money_effect']} → {info['stage']}", flush=True)
        prev = d
    print(f"回填完成，耗时 {time.time()-t0:.0f}s")


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    run()
