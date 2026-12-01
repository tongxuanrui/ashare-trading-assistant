# -*- coding: utf-8 -*-
"""
竞价博弈解码器 —— 9:15-9:25 虚拟撮合轨迹 → 竞价因子（每日全市场一次聚合）。

数据语义（2026-06-11 实测 level2 表）：
  竞价期 BidPrices[1]=虚拟匹配价, BidVolumes[1]=虚拟匹配量（沪深一致）；
  9:25:00 快照 OpenPrice/TotalVolumeTrade = 撮合结果；
  9:20 前可撤单、9:20 后不可撤 → ind_p_0920 vs open 的塌价 = 竞价诱多(假单)。
"""
import logging
from youzi.db import get_conn
from youzi import schema_ext
from youzi.micro.ch import query

logger = logging.getLogger('youzi.micro.auction')

_SQL = """
SELECT
    SecurityID,
    any(PreClosePrice)                                                   AS pre_close,
    argMaxIf(BidPrices[1],  TradeTime, TradeTime <  %(t0920)s)           AS ind_p_0920,
    argMaxIf(toFloat64(BidVolumes[1]), TradeTime, TradeTime < %(t0920)s) AS ind_v_0920,
    argMinIf(BidPrices[1],  TradeTime, TradeTime >= %(t0921)s)           AS ind_p_0921,
    argMaxIf(BidPrices[1],  TradeTime, TradeTime <  %(t0925)s)           AS ind_p_last,
    argMaxIf(toFloat64(BidVolumes[1]), TradeTime, TradeTime < %(t0925)s) AS ind_v_last,
    argMax(OpenPrice, TradeTime)                                         AS open_px,
    argMax(toFloat64(TotalVolumeTrade), TradeTime)                       AS auc_vol,
    max(WithdrawBuyNumber)                                               AS wd_buy,
    max(WithdrawSellNumber)                                              AS wd_sell
FROM level2
WHERE TradeDate = %(d)s
  AND TradeTime BETWEEN %(t0915)s AND %(t0926)s
  AND match(SecurityID, '^[036][0-9]{5}$')
GROUP BY SecurityID
HAVING open_px > 0
"""


def scan_day(date: str) -> int:
    """计算并落库某日全市场竞价因子。返回行数。"""
    p = {
        'd': date,
        't0915': f'{date} 09:15:00', 't0920': f'{date} 09:20:00',
        't0921': f'{date} 09:21:00', 't0925': f'{date} 09:25:00',
        't0926': f'{date} 09:26:00',
    }
    rows = query(_SQL, p)
    if not rows:
        return 0
    conn = get_conn()
    # 昨日总量（手→股 ×100）取自 daily_bars 的上一交易日
    prevdate = conn.execute(
        "SELECT max(trade_date) FROM daily_bars WHERE trade_date < ?", (date,)).fetchone()[0]
    prev_vol = {}
    if prevdate:
        prev_vol = {r[0]: r[1] for r in conn.execute(
            "SELECT code, vol FROM daily_bars WHERE trade_date=?", (prevdate,))}
    out = []
    for r in rows:
        (sid, pre_close, p0920, v0920, p0921, plast, vlast,
         open_px, auc_vol, wdb, wds) = r
        pre_close = float(pre_close or 0)
        open_px = float(open_px or 0)
        if pre_close <= 0 or open_px <= 0:
            continue
        gap = round((open_px / pre_close - 1) * 100, 2)
        pull = round((open_px / p0920 - 1) * 100, 2) if p0920 and p0920 > 0 else None
        pv = (prev_vol.get(sid) or 0) * 100
        ratio = round(auc_vol / pv, 4) if pv > 0 else None
        out.append((date, sid, pre_close,
                    float(p0920 or 0), float(v0920 or 0), float(p0921 or 0),
                    float(plast or 0), float(vlast or 0), open_px, float(auc_vol or 0),
                    gap, pull, ratio, float(wdb or 0), float(wds or 0)))
    conn.executemany("""INSERT OR REPLACE INTO auction_daily
        (trade_date,code,pre_close,ind_p_0920,ind_v_0920,ind_p_0921,ind_p_last,ind_v_last,
         open_px,auc_vol,gap_pct,pull_pct,auc_ratio,wd_buy,wd_sell)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", out)
    conn.commit(); conn.close()
    return len(out)


def run(start='2026-02-02', end=None, skip_existing=True):
    """按日扫描竞价因子。日期范围以 daily_bars 里已有的交易日为准。"""
    schema_ext.ensure()
    conn = get_conn()
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date>=? ORDER BY trade_date",
        (start,))]
    if end:
        days = [d for d in days if d <= end]
    have = {r[0] for r in conn.execute("SELECT DISTINCT trade_date FROM auction_daily")}
    conn.close()
    import time
    t0 = time.time()
    for i, d in enumerate(days):
        if skip_existing and d in have:
            continue
        try:
            n = scan_day(d)
            print(f"[{i+1}/{len(days)}] auction {d}: {n} 只", flush=True)
        except Exception as e:
            print(f"[{i+1}/{len(days)}] auction {d} 失败: {str(e)[:120]}", flush=True)
    print(f"竞价扫描完成，耗时 {time.time()-t0:.0f}s")


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    run()
