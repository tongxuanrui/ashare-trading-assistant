# -*- coding: utf-8 -*-
"""Daily L2 summaries stored exclusively in PostgreSQL."""
from __future__ import annotations

from datetime import date as date_type, datetime

from core.l2_pg import connection, fetchone


def init_l2_summary() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS l2_daily_summary(
                    code text NOT NULL,
                    trade_date date NOT NULL,
                    order_total bigint DEFAULT 0,
                    order_buy_cnt bigint DEFAULT 0,
                    order_sell_cnt bigint DEFAULT 0,
                    order_buy_amount double precision DEFAULT 0,
                    order_sell_amount double precision DEFAULT 0,
                    order_net_amount double precision DEFAULT 0,
                    order_buy_ratio double precision DEFAULT 0,
                    trans_total bigint DEFAULT 0,
                    trans_buy_cnt bigint DEFAULT 0,
                    trans_sell_cnt bigint DEFAULT 0,
                    trans_buy_amount double precision DEFAULT 0,
                    trans_sell_amount double precision DEFAULT 0,
                    trans_net_amount double precision DEFAULT 0,
                    trans_buy_ratio double precision DEFAULT 0,
                    big_order_buy_amount double precision DEFAULT 0,
                    big_order_sell_amount double precision DEFAULT 0,
                    big_order_net double precision DEFAULT 0,
                    big_order_pct double precision DEFAULT 0,
                    big_trans_buy_amount double precision DEFAULT 0,
                    big_trans_sell_amount double precision DEFAULT 0,
                    big_trans_net double precision DEFAULT 0,
                    avg_buy_price double precision DEFAULT 0,
                    avg_sell_price double precision DEFAULT 0,
                    price_spread double precision DEFAULT 0,
                    pressure_score integer DEFAULT 0,
                    pressure_label text DEFAULT 'neutral',
                    total_amount double precision DEFAULT 0,
                    data_completeness text DEFAULT 'full',
                    created_at timestamptz DEFAULT now(),
                    PRIMARY KEY(code,trade_date)
                )
                """
            )


def _iso_date(value) -> str:
    raw = str(value or datetime.now().strftime("%Y%m%d")).replace("-", "")
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"


def compute_and_store_l2_summary(code: str, date: int | str | None = None) -> dict:
    init_l2_summary()
    trade_date = _iso_date(date)
    order = fetchone(
        """
        SELECT COUNT(*),COUNT(*) FILTER (WHERE bs_flag='B'),
               COUNT(*) FILTER (WHERE bs_flag='S'),
               COALESCE(SUM(order_volume*order_price/10000)
                   FILTER (WHERE bs_flag='B'),0),
               COALESCE(SUM(order_volume*order_price/10000)
                   FILTER (WHERE bs_flag='S'),0),
               COALESCE(SUM(order_volume*order_price/10000)
                   FILTER (WHERE bs_flag='B' AND order_volume*order_price>=500000),0),
               COALESCE(SUM(order_volume*order_price/10000)
                   FILTER (WHERE bs_flag='S' AND order_volume*order_price>=500000),0),
               AVG(order_price) FILTER (WHERE bs_flag='B'),
               AVG(order_price) FILTER (WHERE bs_flag='S')
        FROM l2_order WHERE code=%s AND trade_date=%s
        """,
        (code, trade_date),
    )
    trans = fetchone(
        """
        SELECT COUNT(*),COUNT(*) FILTER (WHERE bs_flag='B'),
               COUNT(*) FILTER (WHERE bs_flag='S'),
               COALESCE(SUM(trade_amount/10000) FILTER (WHERE bs_flag='B'),0),
               COALESCE(SUM(trade_amount/10000) FILTER (WHERE bs_flag='S'),0),
               COALESCE(SUM(trade_amount/10000)
                   FILTER (WHERE bs_flag='B' AND trade_amount>=500000),0),
               COALESCE(SUM(trade_amount/10000)
                   FILTER (WHERE bs_flag='S' AND trade_amount>=500000),0)
        FROM l2_trans WHERE code=%s AND trade_date=%s
        """,
        (code, trade_date),
    )
    o_total, o_buy_cnt, o_sell_cnt = map(int, order[:3])
    o_buy, o_sell, big_o_buy, big_o_sell = map(float, order[3:7])
    avg_buy, avg_sell = float(order[7] or 0), float(order[8] or 0)
    t_total, t_buy_cnt, t_sell_cnt = map(int, trans[:3])
    t_buy, t_sell, big_t_buy, big_t_sell = map(float, trans[3:7])
    o_ratio, t_ratio = o_buy/max(o_sell, 1), t_buy/max(t_sell, 1)
    big_o_net, big_t_net = big_o_buy-big_o_sell, big_t_buy-big_t_sell
    big_o_pct = (big_o_buy+big_o_sell)/max(o_buy+o_sell, 1)*100
    spread = avg_buy-avg_sell
    score = (
        (2 if o_ratio > 1.5 else 1 if o_ratio > 1.05 else 0)
        + (2 if big_o_net > 0 and o_ratio > 1.1 else 0)
        + (1 if spread > 0.02 else 0)
        + (1 if big_o_pct > 20 else 0)
        + (1 if t_buy-t_sell > 0 else 0)
        + (1 if t_ratio > 1.1 and o_ratio > 1.1 else 0)
    )
    label = "strong_buy" if score >= 6 else "mild_buy" if score >= 3 else "neutral"
    completeness = "no_order" if not o_total else "no_trans" if not t_total else "sparse" if o_total < 100 else "full"
    values = (
        code, trade_date, o_total, o_buy_cnt, o_sell_cnt, o_buy, o_sell,
        o_buy-o_sell, o_ratio, t_total, t_buy_cnt, t_sell_cnt, t_buy, t_sell,
        t_buy-t_sell, t_ratio, big_o_buy, big_o_sell, big_o_net, big_o_pct,
        big_t_buy, big_t_sell, big_t_net, avg_buy, avg_sell, spread, score,
        label, o_buy+o_sell, completeness,
    )
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO l2_daily_summary
                (code,trade_date,order_total,order_buy_cnt,order_sell_cnt,
                 order_buy_amount,order_sell_amount,order_net_amount,order_buy_ratio,
                 trans_total,trans_buy_cnt,trans_sell_cnt,trans_buy_amount,
                 trans_sell_amount,trans_net_amount,trans_buy_ratio,
                 big_order_buy_amount,big_order_sell_amount,big_order_net,big_order_pct,
                 big_trans_buy_amount,big_trans_sell_amount,big_trans_net,
                 avg_buy_price,avg_sell_price,price_spread,pressure_score,
                 pressure_label,total_amount,data_completeness)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                       %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(code,trade_date) DO UPDATE SET
                  order_total=excluded.order_total,order_buy_cnt=excluded.order_buy_cnt,
                  order_sell_cnt=excluded.order_sell_cnt,
                  order_buy_amount=excluded.order_buy_amount,
                  order_sell_amount=excluded.order_sell_amount,
                  order_net_amount=excluded.order_net_amount,
                  order_buy_ratio=excluded.order_buy_ratio,
                  trans_total=excluded.trans_total,trans_buy_cnt=excluded.trans_buy_cnt,
                  trans_sell_cnt=excluded.trans_sell_cnt,
                  trans_buy_amount=excluded.trans_buy_amount,
                  trans_sell_amount=excluded.trans_sell_amount,
                  trans_net_amount=excluded.trans_net_amount,
                  trans_buy_ratio=excluded.trans_buy_ratio,
                  big_order_buy_amount=excluded.big_order_buy_amount,
                  big_order_sell_amount=excluded.big_order_sell_amount,
                  big_order_net=excluded.big_order_net,big_order_pct=excluded.big_order_pct,
                  big_trans_buy_amount=excluded.big_trans_buy_amount,
                  big_trans_sell_amount=excluded.big_trans_sell_amount,
                  big_trans_net=excluded.big_trans_net,
                  avg_buy_price=excluded.avg_buy_price,
                  avg_sell_price=excluded.avg_sell_price,
                  price_spread=excluded.price_spread,
                  pressure_score=excluded.pressure_score,
                  pressure_label=excluded.pressure_label,
                  total_amount=excluded.total_amount,
                  data_completeness=excluded.data_completeness,
                  created_at=now()
                """,
                values,
            )
    return {
        "code": code, "date": trade_date,
        "order": {"total": o_total, "buy_ratio": round(o_ratio, 2), "net_w": round(o_buy-o_sell)},
        "trans": {"total": t_total, "buy_ratio": round(t_ratio, 2), "net_w": round(t_buy-t_sell)},
        "pressure": {"score": score, "label": label, "spread": round(spread, 3)},
        "completeness": completeness,
    }
