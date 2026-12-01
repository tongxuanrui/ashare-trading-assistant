# -*- coding: utf-8 -*-
"""
封板质量显微镜 —— 对每日涨停池逐票重放 3 秒快照，把"封板手感"量化。

状态机（全部在 ClickHouse 服务端算，单日一条 SQL，只回传聚合结果）：
  at_limit:  LastPrice >= 涨停价-0.005（容差半个tick，防 float32 误差）
  sealed:    at_limit 且 卖一量=0（卖簿被吃光=封死）
产出: 扫板速度/封板前60秒吃单额/开板段数/封单峰值与衰减/尾盘回封/一字板。
"""
import logging
from datetime import datetime
from youzi.db import get_conn
from youzi import schema_ext
from youzi.micro.ch import query

logger = logging.getLogger('youzi.micro.board')

_SQL = """
WITH base AS (
    SELECT SecurityID, TradeTime, LastPrice, UpperLimitPrice,
           AskVolumes[1] AS a1, toFloat64(BidVolumes[1]) AS b1,
           TotalValueTrade AS cum_val,
           ((LastPrice >= UpperLimitPrice - 0.0051) AND (AskVolumes[1] = 0)) AS sealed,
           (LastPrice >= UpperLimitPrice - 0.0051) AS at_limit
    FROM level2
    WHERE TradeDate = %(d)s
      AND SecurityID IN %(codes)s
      AND TradeTime >= %(t0925)s
      AND TradeTime <= %(t1457)s     -- 截到收盘竞价前：14:57-15:00 快照切撮合模式，卖一≠0 会被误判开板
      AND LastPrice > 0
),
fs AS (
    SELECT SecurityID, min(TradeTime) AS first_seal
    FROM base WHERE sealed GROUP BY SecurityID
),
w AS (
    SELECT *, lagInFrame(sealed, 1) OVER
        (PARTITION BY SecurityID ORDER BY TradeTime
         ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS prev_sealed
    FROM base
)
SELECT
    w.SecurityID                                              AS sid,
    any(w.UpperLimitPrice)                                    AS up_limit,
    minIf(w.TradeTime, w.at_limit = 1)                        AS first_touch,
    any(fs.first_seal)                                        AS first_seal,
    countIf(w.prev_sealed = 1 AND w.sealed = 0)               AS open_cnt,
    countIf(w.sealed = 0 AND w.TradeTime > fs.first_seal)     AS open_snaps,
    maxIf(w.b1, w.sealed = 1)                                 AS max_seal_vol,
    argMax(w.b1, w.TradeTime)                                 AS last_b1,
    argMax(w.sealed, w.TradeTime)                             AS closed_sealed,
    maxIf(w.TradeTime, w.sealed = 0 AND w.TradeTime > fs.first_seal) AS last_unseal,
    maxIf(w.cum_val, w.TradeTime <= fs.first_seal)            AS val_at_seal,
    maxIf(w.cum_val, w.TradeTime <= fs.first_seal - INTERVAL 60 SECOND) AS val_60s_before
FROM w
INNER JOIN fs ON fs.SecurityID = w.SecurityID
GROUP BY w.SecurityID
"""


def _t(x):
    """DateTime64 → 'HH:MM:SS'；epoch(1970)视为无效。"""
    if x is None or x.year < 2000:
        return None
    return x.strftime('%H:%M:%S')


def scan_day(date: str) -> int:
    conn = get_conn()
    codes = [r[0] for r in conn.execute(
        "SELECT code FROM limit_up_history WHERE trade_date=?", (date,))]
    if not codes:
        conn.close()
        return 0
    rows = []
    for i in range(0, len(codes), 400):
        chunk = tuple(codes[i:i + 400])
        rows += query(_SQL, {'d': date, 'codes': chunk, 't0925': f'{date} 09:25:00',
                             't1457': f'{date} 14:56:59'})
    out = []
    for r in rows:
        (sid, up_limit, first_touch, first_seal, open_cnt, open_snaps,
         max_seal_vol, last_b1, closed_sealed, last_unseal,
         val_at_seal, val_60s_before) = r
        ft, fseal = _t(first_touch), _t(first_seal)
        if not fseal:
            continue
        seal_secs = None
        if ft and fseal:
            seal_secs = (datetime.strptime(fseal, '%H:%M:%S')
                         - datetime.strptime(ft, '%H:%M:%S')).total_seconds()
        sweep = max(0.0, float(val_at_seal or 0) - float(val_60s_before or 0))
        max_v = float(max_seal_vol or 0)
        fin_v = float(last_b1 or 0) if closed_sealed else 0.0
        decay = round(1 - fin_v / max_v, 3) if max_v > 0 else None
        lu = _t(last_unseal)
        late_reseal = 1 if (closed_sealed and lu and lu > '14:30:00') else 0
        yizi = 1 if (fseal <= '09:25:30' and (open_cnt or 0) == 0 and closed_sealed) else 0
        out.append((date, sid, float(up_limit or 0), ft, fseal, seal_secs, sweep,
                    int(open_cnt or 0), float(open_snaps or 0) * 3.0,
                    max_v, fin_v, decay, late_reseal, yizi, int(bool(closed_sealed))))
    conn.executemany("""INSERT OR REPLACE INTO board_micro
        (trade_date,code,limit_price,first_touch,first_seal,seal_secs,sweep_amt_60s,
         open_cnt,open_total_s,max_seal_vol,final_seal_vol,seal_decay,late_reseal,
         yiziban,closed_sealed)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", out)
    conn.commit(); conn.close()
    return len(out)


def run(start='2026-02-02', end=None, skip_existing=True):
    schema_ext.ensure()
    conn = get_conn()
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM limit_up_history WHERE trade_date>=? ORDER BY trade_date",
        (start,))]
    if end:
        days = [d for d in days if d <= end]
    have = {r[0] for r in conn.execute("SELECT DISTINCT trade_date FROM board_micro")}
    conn.close()
    import time
    t0 = time.time()
    for i, d in enumerate(days):
        if skip_existing and d in have:
            continue
        try:
            n = scan_day(d)
            print(f"[{i+1}/{len(days)}] board {d}: {n} 只", flush=True)
        except Exception as e:
            print(f"[{i+1}/{len(days)}] board {d} 失败: {str(e)[:150]}", flush=True)
    print(f"封板显微镜完成，耗时 {time.time()-t0:.0f}s")


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    run()
