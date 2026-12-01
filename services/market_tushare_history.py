"""Backfill compact full-market breadth from Tushare daily bars."""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta

from core.l2_pg import connection, fetchall
from core.market_crosscheck import sync_indices
from core.tushare_proxy import get_proxy


def ensure_schema() -> None:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS market_breadth_daily(
                 trade_date date PRIMARY KEY,stock_count integer NOT NULL,
                 advance_count integer NOT NULL,decline_count integer NOT NULL,
                 flat_count integer NOT NULL,advance_ratio double precision NOT NULL,
                 median_pct_chg double precision,limit_up_count integer NOT NULL DEFAULT 0,
                 limit_down_count integer NOT NULL DEFAULT 0,total_amount double precision,
                 source_type text NOT NULL DEFAULT 'Tushare',
                 completeness_status text NOT NULL DEFAULT 'COMPLETE',
                 calculated_at timestamptz NOT NULL DEFAULT now())"""
        )


def recent_open_dates(pro, days: int) -> list[str]:
    end = date.today()
    start = end - timedelta(days=max(400, days * 2))
    frame = pro.trade_cal(
        exchange="", start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"), is_open="1",
        fields="cal_date,is_open",
    )
    values = sorted(str(value) for value in frame.cal_date.tolist())
    return values[-days:]


def aggregate_daily(frame) -> dict:
    values = frame.copy()
    values = values[values.ts_code.astype(str).str.endswith((".SH", ".SZ"))]
    pct = values.pct_chg.astype(float)
    total = len(values)
    advances = int((pct > 0).sum())
    declines = int((pct < 0).sum())
    return {
        "stock_count": total, "advance_count": advances,
        "decline_count": declines, "flat_count": total - advances - declines,
        "advance_ratio": advances / total if total else 0.0,
        "median_pct_chg": float(pct.median()) if total else None,
        "limit_up_count": int((pct >= 9.5).sum()),
        "limit_down_count": int((pct <= -9.5).sum()),
        "total_amount": float(values.amount.astype(float).sum()) * 1000 if total else 0.0,
    }


def run(days: int = 260, batch: int = 30, force: bool = False) -> dict:
    ensure_schema()
    pro = get_proxy()
    dates = recent_open_dates(pro, days)
    existing = {
        row[0].strftime("%Y%m%d")
        for row in fetchall("SELECT trade_date FROM market_breadth_daily")
    }
    missing = dates if force else [value for value in dates if value not in existing]
    selected = missing[-max(1, int(batch)):]
    completed = []
    with connection() as conn, conn.cursor() as cur:
        for value in selected:
            frame = pro.daily(
                trade_date=value,
                fields="ts_code,trade_date,pct_chg,amount",
            )
            if frame is None or frame.empty:
                continue
            item = aggregate_daily(frame)
            trade_date = datetime.strptime(value, "%Y%m%d").date()
            cur.execute(
                """INSERT INTO market_breadth_daily(
                     trade_date,stock_count,advance_count,decline_count,flat_count,
                     advance_ratio,median_pct_chg,limit_up_count,limit_down_count,total_amount)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(trade_date) DO UPDATE SET
                     stock_count=EXCLUDED.stock_count,advance_count=EXCLUDED.advance_count,
                     decline_count=EXCLUDED.decline_count,flat_count=EXCLUDED.flat_count,
                     advance_ratio=EXCLUDED.advance_ratio,
                     median_pct_chg=EXCLUDED.median_pct_chg,
                     limit_up_count=EXCLUDED.limit_up_count,
                     limit_down_count=EXCLUDED.limit_down_count,
                     total_amount=EXCLUDED.total_amount,calculated_at=now()""",
                (trade_date,item["stock_count"],item["advance_count"],
                 item["decline_count"],item["flat_count"],item["advance_ratio"],
                 item["median_pct_chg"],item["limit_up_count"],
                 item["limit_down_count"],item["total_amount"]),
            )
            completed.append(value)
    index_rows = sync_indices(pro, days=max(320, days + 30))
    return {"requested_days":days,"missing_before":len(missing),
            "selected":selected,"completed":completed,
            "remaining":max(0,len(missing)-len(completed)),
            "index_rows_upserted":index_rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days",type=int,default=260)
    parser.add_argument("--batch",type=int,default=30)
    parser.add_argument("--force",action="store_true")
    args=parser.parse_args()
    print(json.dumps(run(args.days,args.batch,args.force),ensure_ascii=False,default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
