# -*- coding: utf-8 -*-
"""v5.2 外围实时批量数据层。

不包含、复制或修改任何 v5.2/v6.2 评分逻辑。本模块只把原先逐股 I/O
等价地批量准备为“单轮只读快照”，供锁定引擎在一次运行中复用。
"""
from __future__ import annotations

import os
import hashlib
import json
import threading
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date as date_type, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

import pandas as pd

DB_PATH = "./data/openclaw.db"


def _use_pg(db_path: str) -> bool:
    """L2 is PostgreSQL-only; db_path remains a deprecated API argument."""
    return True


def bare(code: str) -> str:
    return str(code).replace(".SH", "").replace(".SZ", "").replace(".XSHG", "").replace(".XSHE", "")


def norm(code: str) -> str:
    code = str(code)
    if "." in code:
        return code
    return code + (".SH" if code.startswith(("6", "9")) else ".SZ")


def chunks(values: Sequence[str], size: int = 35) -> Iterable[List[str]]:
    for pos in range(0, len(values), size):
        yield list(values[pos:pos + size])


def _event_timestamp(trade_date: object, event_time: object) -> str | None:
    """Build an exchange-time timestamp from HHMMSSmmm text."""
    digits = "".join(ch for ch in str(event_time or "") if ch.isdigit()).zfill(9)
    if len(digits) < 6:
        return None
    try:
        day = (
            trade_date
            if isinstance(trade_date, date_type)
            else datetime.strptime(str(trade_date)[:10], "%Y-%m-%d").date()
        )
        value = datetime.combine(
            day,
            datetime.strptime(digits[:6], "%H%M%S").time(),
        ).replace(microsecond=int((digits[6:9] + "000")[:3]) * 1000)
        return value.astimezone().isoformat()
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Universe:
    stocks: Tuple[Tuple[str, str, str], ...]
    version: str

    @property
    def codes(self) -> List[str]:
        return [row[0] for row in self.stocks]


def load_universe(db_path: str = DB_PATH) -> Universe:
    """Load the one production universe directly from ``watchlist``.

    The version is a read-only content hash.  It detects a mid-cycle pool
    change without creating a second registry or writing to the production DB.
    """
    if _use_pg(db_path):
        from core.mqtt_config import get_subscription_snapshot

        snapshot = get_subscription_snapshot()
        stocks = tuple((norm(code), "", "dynamic") for code in snapshot.stocks)
        return Universe(stocks, snapshot.revision)

    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    try:
        rows = db.execute(
            "SELECT code,COALESCE(name,''),COALESCE(pool_type,'monitor') "
            "FROM watchlist WHERE is_active=1 ORDER BY code"
        ).fetchall()
    finally:
        db.close()
    stocks = tuple((norm(bare(code)), name, pool_type) for code, name, pool_type in rows)
    payload = json.dumps(stocks, ensure_ascii=False, separators=(",", ":"))
    version = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return Universe(stocks, version)


def _placeholders(n: int) -> str:
    return ",".join("?" for _ in range(n))


def batch_local_trans(codes: Sequence[str], date: str, db_path: str = DB_PATH) -> Dict[str, dict]:
    """等价于逐股 get_local_trans_today，按代码批量聚合。"""
    bc = [bare(c) for c in codes]
    # A newly rotated symbol legitimately has no rows for dates before it was
    # subscribed.  Keep every requested code explicit so callers can treat
    # zero data as incomplete evidence instead of confusing it with a broken
    # batch response.
    out: Dict[str, dict] = {
        code: {
            "total": 0, "buy_cnt": 0, "sell_cnt": 0,
            "buy_amt": 0.0, "sell_amt": 0.0, "net_amt": 0.0,
            "bs_ratio": 0.0, "buy_pct": 0.0,
            "big_buy_amt": 0.0, "big_sell_amt": 0.0,
            "big_net_amt": 0.0, "big_buy_pct": 0.0,
            "window_scope": "full_session_cumulative",
            "source": "MQTT_today", "event_time": "",
        }
        for code in bc
    }
    if _use_pg(db_path):
        from core.l2_pg import fetchall_dict

        rows = fetchall_dict(
            """
            SELECT code,COUNT(*) FILTER (WHERE bs_flag IN ('B','S')) total,
                   COUNT(*) FILTER (WHERE bs_flag='B') buy_cnt,
                   COUNT(*) FILTER (WHERE bs_flag='S') sell_cnt,
                   COALESCE(SUM(trade_price*trade_volume) FILTER (WHERE bs_flag='B'),0) buy_amt,
                   COALESCE(SUM(trade_price*trade_volume) FILTER (WHERE bs_flag='S'),0) sell_amt,
                   COALESCE(SUM(trade_price*trade_volume) FILTER
                       (WHERE bs_flag='B' AND trade_price*trade_volume>=300000),0) big_buy,
                   COALESCE(SUM(trade_price*trade_volume) FILTER
                       (WHERE bs_flag='S' AND trade_price*trade_volume>=300000),0) big_sell,
                   MAX(created_at) FILTER (WHERE bs_flag IN ('B','S'))
                     max_event_time
            FROM l2_trans WHERE trade_date=%s AND code=ANY(%s)
            GROUP BY code
            """,
            (date, bc),
        )
        for r in rows:
            ba, sa = float(r["buy_amt"] or 0), float(r["sell_amt"] or 0)
            bb, sb = float(r["big_buy"] or 0), float(r["big_sell"] or 0)
            out[r["code"]] = {
                "total": int(r["total"]), "buy_cnt": int(r["buy_cnt"] or 0),
                "sell_cnt": int(r["sell_cnt"] or 0), "buy_amt": ba, "sell_amt": sa,
                "net_amt": ba-sa,
                "bs_ratio": round(int(r["buy_cnt"] or 0)/max(1, int(r["sell_cnt"] or 0)), 2),
                "buy_pct": round(int(r["buy_cnt"] or 0)/max(1, int(r["buy_cnt"] or 0)+int(r["sell_cnt"] or 0)), 4),
                "big_buy_amt": bb, "big_sell_amt": sb, "big_net_amt": bb-sb,
                "big_buy_pct": round(bb/max(1,bb+sb), 4),
                "window_scope": "full_session_cumulative",
                "source": "MQTT_today", "event_time": str(r["max_event_time"] or ""),
            }
        return out

    with sqlite3.connect(db_path, timeout=30) as db:
        db.row_factory = sqlite3.Row
        for group in chunks(bc, 100):
            sql = f"""
                SELECT code, COUNT(*) total,
                       SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END) buy_cnt,
                       SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END) sell_cnt,
                       SUM(CASE WHEN bs_flag='B' THEN trade_price*trade_volume ELSE 0 END) buy_amt,
                       SUM(CASE WHEN bs_flag='S' THEN trade_price*trade_volume ELSE 0 END) sell_amt,
                       SUM(CASE WHEN bs_flag='B' AND trade_volume>=50000 THEN trade_price*trade_volume ELSE 0 END) big_buy,
                       SUM(CASE WHEN bs_flag='S' AND trade_volume>=50000 THEN trade_price*trade_volume ELSE 0 END) big_sell,
                       MAX(COALESCE(trade_time,created_at)) max_event_time
                FROM l2_trans WHERE trade_date=? AND code IN ({_placeholders(len(group))})
                GROUP BY code
            """
            for r in db.execute(sql, [date, *group]):
                ba, sa = float(r["buy_amt"] or 0), float(r["sell_amt"] or 0)
                bb, sb = float(r["big_buy"] or 0), float(r["big_sell"] or 0)
                out[r["code"]] = {
                    "total": int(r["total"]), "buy_cnt": int(r["buy_cnt"] or 0),
                    "sell_cnt": int(r["sell_cnt"] or 0), "buy_amt": ba, "sell_amt": sa,
                    "net_amt": ba-sa, "bs_ratio": round(int(r["buy_cnt"] or 0)/max(1, int(r["sell_cnt"] or 0)), 2),
                    "big_buy_amt": bb, "big_sell_amt": sb, "big_net_amt": bb-sb,
                    "source": "MQTT_today", "event_time": str(r["max_event_time"] or ""),
                }
    return out


def batch_local_orders(codes: Sequence[str], date: str, db_path: str = DB_PATH) -> Dict[str, dict]:
    """等价于 get_local_order_today，包括原接口的通道单向统计。"""
    out: Dict[str, dict] = {}
    bc = [bare(c) for c in codes]
    if _use_pg(db_path):
        from core.l2_pg import fetchall_dict

        base = fetchall_dict(
            """
            SELECT code,COUNT(*) total,
                   COUNT(*) FILTER (WHERE bs_flag='B') buy_cnt,
                   COUNT(*) FILTER (WHERE bs_flag='S') sell_cnt
            FROM l2_order WHERE trade_date=%s AND code=ANY(%s) GROUP BY code
            """,
            (date, bc),
        )
        suspicious = fetchall_dict(
            """
            SELECT code,channel,COUNT(*) cnt,
                   COALESCE(SUM(order_volume) FILTER (WHERE bs_flag='B'),0) bv,
                   COALESCE(SUM(order_volume) FILTER (WHERE bs_flag='S'),0) sv
            FROM l2_order WHERE trade_date=%s AND code=ANY(%s)
            GROUP BY code,channel
            HAVING COUNT(*)>=10 AND (
                COALESCE(SUM(order_volume) FILTER (WHERE bs_flag='B'),0)=0 OR
                COALESCE(SUM(order_volume) FILTER (WHERE bs_flag='S'),0)=0)
            """,
            (date, bc),
        )
        by_code: Dict[str, List[dict]] = {}
        for row in suspicious:
            by_code.setdefault(row["code"], []).append(row)
        for r in base:
            rows = sorted(by_code.get(r["code"], []), key=lambda x: x["cnt"], reverse=True)[:3]
            sc = sum(int(x["cnt"]) for x in rows)
            spoof = min(10, sc // 50)
            out[r["code"]] = {
                "total": int(r["total"]), "buy_cnt": int(r["buy_cnt"] or 0),
                "sell_cnt": int(r["sell_cnt"] or 0),
                "buy_ratio": round(int(r["buy_cnt"] or 0)/max(1, int(r["total"])), 2),
                "spoof_score": spoof,
                "spoof_detail": f"拆单嫌疑: {len(rows)}通道单向" if spoof >= 5 else "",
                "source": "MQTT_today",
            }
        return out

    with sqlite3.connect(db_path, timeout=30) as db:
        db.row_factory = sqlite3.Row
        for group in chunks(bc, 100):
            ph = _placeholders(len(group))
            base = db.execute(f"""
                SELECT code,COUNT(*) total,
                       SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END) buy_cnt,
                       SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END) sell_cnt
                FROM l2_order WHERE trade_date=? AND code IN ({ph}) GROUP BY code
            """, [date, *group]).fetchall()
            suspicious = db.execute(f"""
                SELECT code,channel,COUNT(*) cnt,
                       SUM(CASE WHEN bs_flag='B' THEN order_volume ELSE 0 END) bv,
                       SUM(CASE WHEN bs_flag='S' THEN order_volume ELSE 0 END) sv
                FROM l2_order WHERE trade_date=? AND code IN ({ph})
                GROUP BY code,channel HAVING cnt>=10 AND (bv=0 OR sv=0)
            """, [date, *group]).fetchall()
            by_code: Dict[str, List[sqlite3.Row]] = {}
            for row in suspicious:
                by_code.setdefault(row["code"], []).append(row)
            for r in base:
                rows = sorted(by_code.get(r["code"], []), key=lambda x: x["cnt"], reverse=True)[:3]
                sc = sum(x["cnt"] for x in rows)
                spoof = min(10, sc // 50)
                out[r["code"]] = {
                    "total": int(r["total"]), "buy_cnt": int(r["buy_cnt"] or 0),
                    "sell_cnt": int(r["sell_cnt"] or 0),
                    "buy_ratio": round(int(r["buy_cnt"] or 0)/max(1, int(r["total"])), 2),
                    "spoof_score": spoof,
                    "spoof_detail": f"拆单嫌疑! {len(rows)}通道单向>20笔" if spoof >= 5 else "",
                    "source": "MQTT_today",
                }
    return out


def batch_local_l2_status(codes: Sequence[str], date: str, db_path: str = DB_PATH) -> Dict[str, dict]:
    """Return per-code stream dates/timestamps; missing codes remain explicit."""
    bc = [bare(code) for code in codes]
    out = {
        code: {
            "trans_count": 0, "trans_trade_date": None, "trans_latest_at": None,
            "order_count": 0, "order_trade_date": None, "order_latest_at": None,
        }
        for code in bc
    }
    if _use_pg(db_path):
        from core.l2_pg import fetchall_dict

        for table, prefix, event_column in (
            ("l2_trans", "trans", "trade_time"),
            ("l2_order", "order", "order_time"),
        ):
            rows = fetchall_dict(
                f"""
                SELECT code,
                       COUNT(*) FILTER (WHERE bs_flag IN ('B','S')) cnt,
                       MAX(trade_date) FILTER
                         (WHERE bs_flag IN ('B','S')) trade_date,
                       MAX({event_column}) FILTER
                         (WHERE bs_flag IN ('B','S')) latest_event_time
                FROM {table}
                WHERE trade_date=%s AND code=ANY(%s)
                GROUP BY code
                """,
                (date, bc),
            )
            for row in rows:
                latest_at = _event_timestamp(
                    row["trade_date"], row["latest_event_time"]
                )
                out[row["code"]].update({
                    f"{prefix}_count": int(row["cnt"] or 0),
                    f"{prefix}_trade_date": str(row["trade_date"] or "") or None,
                    f"{prefix}_latest_at": latest_at,
                })
        return out

    with sqlite3.connect(db_path, timeout=45) as db:
        db.row_factory = sqlite3.Row
        for group in chunks(bc, 100):
            ph = _placeholders(len(group))
            for row in db.execute(
                f"""SELECT code,COUNT(*) cnt,MAX(trade_date) trade_date,
                    MAX(COALESCE(trade_time,created_at)) latest_at
                    FROM l2_trans WHERE trade_date=? AND code IN ({ph}) GROUP BY code""",
                [date, *group],
            ):
                out[row["code"]].update({
                    "trans_count": int(row["cnt"] or 0),
                    "trans_trade_date": str(row["trade_date"] or "") or None,
                    "trans_latest_at": str(row["latest_at"] or "") or None,
                })
            for row in db.execute(
                f"""SELECT code,COUNT(*) cnt,MAX(trade_date) trade_date,
                    MAX(COALESCE(order_time,created_at)) latest_at
                    FROM l2_order WHERE trade_date=? AND code IN ({ph}) GROUP BY code""",
                [date, *group],
            ):
                out[row["code"]].update({
                    "order_count": int(row["cnt"] or 0),
                    "order_trade_date": str(row["trade_date"] or "") or None,
                    "order_latest_at": str(row["latest_at"] or "") or None,
                })
    return out


def _split_result(b_clusters: int, s_clusters: int, heavy_ticks: int,
                  big_sell_price, small_sell_price) -> dict:
    """逐字遵循 core.split_detector 的阈值和计分顺序。"""
    signals, score = [], 0
    total = b_clusters + s_clusters
    if total > 0 and s_clusters > b_clusters * 1.5:
        signals.append(f"时间聚类: 卖{s_clusters}组 vs 买{b_clusters}组(程序化卖出)"); score += 30
    elif total > 10:
        signals.append(f"时间聚类: {total}组(高频交易特征)"); score += 15
    if heavy_ticks >= 5:
        signals.append(f"价位聚类: {heavy_ticks}个价位卖压集中(系统性卖出)"); score += 25
    elif heavy_ticks >= 3:
        signals.append(f"价位聚类: {heavy_ticks}个价位有卖压"); score += 10
    if big_sell_price and small_sell_price:
        deviation = abs(big_sell_price-small_sell_price)/small_sell_price*100
        if deviation < .5:
            signals.append(f"均价偏离: 大卖{big_sell_price:.2f}≈小卖{small_sell_price:.2f}(仅差{deviation:.1f}% → 同源出货)"); score += 25
        elif deviation < 1:
            signals.append(f"均价偏离: {deviation:.1f}%(偏小,可疑)"); score += 10
    is_sell, is_buy = s_clusters > b_clusters*1.5, b_clusters > s_clusters*1.5
    splitting, accumulation = score >= 60 and is_sell, score >= 60 and is_buy
    label = f"[拆单出货{score}%]" if splitting else (f"[拆单吸筹{score}%]" if accumulation else (f"[可疑{score}%]" if score >= 40 else ""))
    return {"splitting": splitting, "accumulation": accumulation, "signals": signals,
            "confidence": min(score, 100), "label": label}


def batch_split_detection(codes: Sequence[str], date: str, db_path: str = DB_PATH) -> Dict[str, dict]:
    """原三层拆单算法的等价批量实现，不简化任何维度。"""
    bc = [bare(c) for c in codes]
    state = {c: {"b": 0, "s": 0, "heavy": 0, "big": None, "small": None} for c in bc}
    if _use_pg(db_path):
        from core.l2_pg import fetchall_dict

        for r in fetchall_dict(
            """
            SELECT code,trade_time,bs_flag,COUNT(*) cnt FROM l2_trans
            WHERE trade_date=%s AND code=ANY(%s)
              AND bs_flag IN ('B','S')
              AND trade_time NOT BETWEEN '925000' AND '931000'
            GROUP BY code,trade_time,bs_flag HAVING COUNT(*)>=5
            """,
            (date, bc),
        ):
            if r["bs_flag"] == "B":
                state[r["code"]]["b"] += 1
            elif r["bs_flag"] == "S":
                state[r["code"]]["s"] += 1
        for r in fetchall_dict(
            """
            SELECT code,ROUND(trade_price::numeric,1) tick,COUNT(*) cnt,
                   COALESCE(SUM(trade_volume) FILTER (WHERE bs_flag='S'),0)-
                   COALESCE(SUM(trade_volume) FILTER (WHERE bs_flag='B'),0) net_sell
            FROM l2_trans WHERE trade_date=%s AND code=ANY(%s)
              AND bs_flag IN ('B','S')
            GROUP BY code,tick HAVING COUNT(*)>50
            """,
            (date, bc),
        ):
            if float(r["net_sell"] or 0) > 5000:
                state[r["code"]]["heavy"] += 1
        for r in fetchall_dict(
            """
            SELECT code,
                   CASE WHEN trade_price*trade_volume>=500000 THEN 'big' ELSE 'small' END tier,
                   bs_flag,AVG(trade_price) avg_price,COUNT(*) cnt
            FROM l2_trans WHERE trade_date=%s AND code=ANY(%s)
              AND bs_flag IN ('B','S')
            GROUP BY code,tier,bs_flag
            """,
            (date, bc),
        ):
            if r["bs_flag"] == "S" and r["tier"] in ("big", "small"):
                state[r["code"]][r["tier"]] = float(r["avg_price"])
        return {
            c: _split_result(v["b"], v["s"], v["heavy"], v["big"], v["small"])
            for c, v in state.items()
        }

    with sqlite3.connect(db_path, timeout=45) as db:
        db.row_factory = sqlite3.Row
        for group in chunks(bc, 50):
            ph = _placeholders(len(group))
            q1 = f"""SELECT code,trade_time,bs_flag,COUNT(*) cnt FROM l2_trans
                WHERE trade_date=? AND code IN ({ph}) AND trade_time NOT BETWEEN '925000' AND '931000'
                GROUP BY code,trade_time,bs_flag HAVING cnt>=5"""
            for r in db.execute(q1, [date, *group]):
                if r["bs_flag"] == "B": state[r["code"]]["b"] += 1
                elif r["bs_flag"] == "S": state[r["code"]]["s"] += 1
            q2 = f"""SELECT code,ROUND(trade_price,1) tick,COUNT(*) cnt,
                SUM(CASE WHEN bs_flag='S' THEN trade_volume ELSE 0 END)-
                SUM(CASE WHEN bs_flag='B' THEN trade_volume ELSE 0 END) net_sell
                FROM l2_trans WHERE trade_date=? AND code IN ({ph})
                GROUP BY code,tick HAVING cnt>50"""
            for r in db.execute(q2, [date, *group]):
                if float(r["net_sell"] or 0) > 5000: state[r["code"]]["heavy"] += 1
            q3 = f"""SELECT code,CASE WHEN trade_price*trade_volume>=500000 THEN 'big' ELSE 'small' END tier,
                bs_flag,AVG(trade_price) avg_price,COUNT(*) cnt FROM l2_trans
                WHERE trade_date=? AND code IN ({ph}) GROUP BY code,tier,bs_flag"""
            for r in db.execute(q3, [date, *group]):
                if r["bs_flag"] == "S" and r["tier"] in ("big", "small"):
                    state[r["code"]][r["tier"]] = r["avg_price"]
    return {c: _split_result(v["b"], v["s"], v["heavy"], v["big"], v["small"]) for c, v in state.items()}


def fetch_daily_parallel(codes: Sequence[str], workers: int = 8) -> Dict[str, pd.DataFrame]:
    """用ProxyPro适配器批量查daily 兼容limit语法"""
    from core.tushare_proxy import ProxyPro
    out={}
    proxy=ProxyPro()
    for code in codes:
        try:
            df=proxy.daily(ts_code=code,limit=60)
            if df is not None and not df.empty:
                out[code]=df
        except: pass
    return out


def fetch_rt(codes: Sequence[str]) -> Tuple[pd.DataFrame, str, str]:
    from core.tushare_proxy import get_proxy

    pro = get_proxy()
    frames, started = [], datetime.now().astimezone().isoformat()
    for group in chunks(list(codes), 30):
        df = pro.rt_k(ts_code=",".join(group))
        if df is not None and not df.empty: frames.append(df)
    completed = datetime.now().astimezone().isoformat()
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), started, completed


def fetch_ch_history(codes: Sequence[str], batch_size: int = 35) -> Dict[str, Dict[str, dict]]:
    """分市场、分批读取历史逐笔聚合；保留最近日期供原接口按日/多日读取。"""
    from core.ch_query_gateway import QueryPolicy, fetch_transaction_flow
    from core.channel_b_scanner import recent_trade_dates
    from core.tushare_proxy import get_proxy

    out: Dict[str, Dict[str, dict]] = {bare(c): {} for c in codes}
    # The locked engine requests six prior sessions.  Eight gives calendar
    # recovery headroom without scanning twenty days of billion-row tables.
    dates = recent_trade_dates(
        get_proxy(), as_of=datetime.now().date() - timedelta(days=1), count=8
    )
    rows = fetch_transaction_flow(
        codes,
        dates,
        big_amount=1_000_000,
        policy=QueryPolicy(
            batch_size=min(max(1, batch_size), 20),
            max_execution_time=45,
            max_result_rows=50000,
        ),
    )
    for code, per_day in rows.items():
        for day, item in per_day.items():
            buy_cnt, sell_cnt = item["buy_count"], item["sell_count"]
            out.setdefault(code, {})[day] = {
                "total": item["total"],
                "buy_cnt": buy_cnt,
                "sell_cnt": sell_cnt,
                "buy_amt": item["buy_amount"],
                "sell_amt": item["sell_amount"],
                "net_amt": item["net_amount"],
                "bs_ratio": round(buy_cnt / max(1, sell_cnt), 2),
                "big_buy_amt": item["big_buy_amount"],
                "big_sell_amt": item["big_sell_amount"],
                "big_net_amt": item["big_net_amount"],
                "source": "ClickHouse",
                "window_scope": "full_session_cumulative",
            }
    return out


@dataclass
class RealtimeSnapshot:
    universe: Universe
    created_at: str
    daily: Dict[str, pd.DataFrame]
    rt: pd.DataFrame
    local_trans: Dict[str, dict]
    local_orders: Dict[str, dict]
    splits: Dict[str, dict]
    history: Dict[str, Dict[str, dict]]
    l2_status: Dict[str, dict]
    l2_health: Dict[str, object]
    rt_started_at: str
    rt_completed_at: str
    timings: Dict[str, float] = field(default_factory=dict)


def build_snapshot(
    db_path: str = DB_PATH,
    daily_workers: int = 8,
    *,
    include_daily: bool = True,
) -> RealtimeSnapshot:
    universe = load_universe(db_path)
    codes, today = universe.codes, datetime.now().strftime("%Y-%m-%d")
    timings, started = {}, time.perf_counter()
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="v52-source") as pool:
        f_daily = (
            pool.submit(fetch_daily_parallel, codes, daily_workers)
            if include_daily else None
        )
        f_rt = pool.submit(fetch_rt, codes)
        f_local = pool.submit(batch_local_trans, codes, today, db_path)
        f_history = pool.submit(fetch_ch_history, codes)
        daily = f_daily.result() if f_daily is not None else {}
        timings["daily"] = time.perf_counter()-started
        rt, rt_start, rt_end = f_rt.result(); timings["rt"] = time.perf_counter()-started
        local = f_local.result(); timings["local_trans"] = time.perf_counter()-started
        history = f_history.result(); timings["ch_history"] = time.perf_counter()-started
    orders = batch_local_orders(codes, today, db_path); timings["orders"] = time.perf_counter()-started
    l2_status = batch_local_l2_status(codes, today, db_path); timings["l2_status"] = time.perf_counter()-started
    if _use_pg(db_path):
        splits = batch_split_detection(codes, today, db_path)
        from core.l2_pg import fetchone
        l2row = fetchone(
            """SELECT COUNT(DISTINCT code),MAX(created_at)
               FROM l2_trans
               WHERE trade_date=%s AND bs_flag IN ('B','S')""",
            (today,),
        )
    else:
        from core.v52_split_aggregate import detect_many
        splits = detect_many(codes, today, db_path)
        with sqlite3.connect(db_path, timeout=10) as db:
            l2row = db.execute(
                "SELECT COUNT(DISTINCT code),MAX(created_at) FROM l2_trans WHERE trade_date=?",
                (today,),
            ).fetchone()
    timings["splits"] = time.perf_counter()-started
    l2_health = {"covered_codes": int(l2row[0] or 0), "latest_created_at_utc": l2row[1]}
    timings["total"] = time.perf_counter()-started
    return RealtimeSnapshot(universe, datetime.now().astimezone().isoformat(), daily, rt, local, orders,
                            splits, history, l2_status, l2_health, rt_start, rt_end, timings)


class SnapshotProxy:
    def __init__(self, snapshot: RealtimeSnapshot): self.snapshot = snapshot
    def daily(self, ts_code: str, limit: int = 60, **_):
        df = self.snapshot.daily.get(norm(ts_code))
        return df.copy() if df is not None else pd.DataFrame()


class SnapshotRTPro:
    def __init__(self, snapshot: RealtimeSnapshot, delegate):
        self.snapshot, self.delegate = snapshot, delegate
    def rt_k(self, ts_code: str, **_):
        wanted = {norm(x.strip()) for x in ts_code.split(",")}
        df = self.snapshot.rt
        if df.empty or "ts_code" not in df: return pd.DataFrame()
        return df[df["ts_code"].map(norm).isin(wanted)].copy()
    def __getattr__(self, name): return getattr(self.delegate, name)
