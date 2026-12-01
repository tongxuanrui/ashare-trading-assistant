# -*- coding: utf-8 -*-
"""Daily stock/sector L2 features outside the locked scoring engines."""
from __future__ import annotations

from datetime import date, datetime
import json
from pathlib import Path
import statistics
from typing import Iterable, Mapping, Sequence
from uuid import uuid4

from core.ch_query_gateway import (
    QueryPolicy,
    create_readonly_client,
    execute_days_batched,
    split_by_market,
)
from core.l2_pg import connection, fetchall_dict


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "sql" / "create_l2_daily_features_pg.sql"
FEATURE_VERSION = "l2-daily-v1"


def ensure_schema() -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()


def new_run(trade_date: date, source_type: str, scope: str, expected: int) -> str:
    run_id = f"{trade_date:%Y%m%d}:{source_type}:{uuid4().hex[:12]}"
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO l2_feature_runs
                   (run_id,trade_date,source_type,scope,feature_version,status,
                    expected_count)
                   VALUES(%s,%s,%s,%s,%s,'running',%s)""",
                (run_id, trade_date, source_type, scope, FEATURE_VERSION, expected),
            )
        conn.commit()
    return run_id


def finish_run(run_id: str, status: str, completed: int, expected: int,
               *, error: str | None = None, metadata: Mapping | None = None) -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE l2_feature_runs
                   SET status=%s,completed_count=%s,complete_ratio=%s,
                       completed_at=now(),error=%s,metadata=%s::jsonb
                   WHERE run_id=%s""",
                (
                    status,
                    completed,
                    completed / max(1, expected),
                    error,
                    json.dumps(dict(metadata or {}), ensure_ascii=False, default=str),
                    run_id,
                ),
            )
        conn.commit()


def _ch_sql(table: str, price: str, volume: str, event_time: str,
            event_filter: str) -> str:
    amount = f"({price}*{volume})"
    hm = f"(toHour({event_time})*100+toMinute({event_time}))"
    valid = "(BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo)"
    buy = f"({valid} AND BuyNo>SellNo)"
    sell = f"({valid} AND BuyNo<SellNo)"
    signed = f"if({buy},{amount},if({sell},-{amount},0))"
    return f"""
    SELECT SecurityID,count(),
      countIf({valid}),countIf(BuyNo=0 OR SellNo=0),
      countIf(BuyNo>0 AND SellNo>0 AND BuyNo=SellNo),
      sum({amount}),sumIf({amount},{buy}),sumIf({amount},{sell}),
      countIf({buy}),countIf({sell}),
      sumIf({volume},{buy}),sumIf({volume},{sell}),
      sumIf({amount},{buy} AND {amount}<100000),
      sumIf({amount},{sell} AND {amount}<100000),
      sumIf({amount},{buy} AND {amount}>=100000 AND {amount}<300000),
      sumIf({amount},{sell} AND {amount}>=100000 AND {amount}<300000),
      sumIf({amount},{buy} AND {amount}>=300000 AND {amount}<1000000),
      sumIf({amount},{sell} AND {amount}>=300000 AND {amount}<1000000),
      sumIf({amount},{buy} AND {amount}>=1000000),
      sumIf({amount},{sell} AND {amount}>=1000000),
      sumIf({signed},{hm}<1000),
      sumIf({signed},{hm}<1130),
      sumIf({signed},{hm}>=1300),
      sumIf({signed},{hm}>=1430),
      min({event_time}),max({event_time})
    FROM {table}
    PREWHERE TradeDate=toDate(%(trade_date)s)
    WHERE SecurityID IN %(codes)s AND {event_filter}
    GROUP BY SecurityID
    """


SH_FEATURE_SQL = _ch_sql(
    "share.ngts_tick", "Price", "Volume", "TickTime", "TickType='T'"
)
SZ_FEATURE_SQL = _ch_sql(
    "share.trans", "TradePrice", "TradeVolume", "TradeTime", "ExecType='1'"
)


def listed_a_share_master() -> tuple[list[str], dict[str, str]]:
    from core.tushare_proxy import get_proxy

    frame = get_proxy().stock_basic(
        exchange="", list_status="L", fields="ts_code,symbol,name"
    )
    if frame is None or frame.empty:
        raise RuntimeError("stock_basic returned no listed securities")
    names = {}
    for row in frame.to_dict("records"):
        code = str(row.get("symbol") or row.get("ts_code") or "")[:6]
        if len(code) == 6 and code.isdigit() and code.startswith(("0", "3", "6")):
            names[code] = str(row.get("name") or code)
    return sorted(names), names


def sync_tushare_industry_membership(trade_date: date) -> int:
    """Persist an as-of industry membership snapshot for reproducible rotation."""
    from core.tushare_proxy import get_proxy
    from psycopg2.extras import execute_values

    frame = get_proxy().stock_basic(
        exchange="", list_status="L",
        fields="ts_code,symbol,name,industry",
    )
    if frame is None or frame.empty:
        raise RuntimeError("stock_basic industry membership is empty")
    values = []
    for row in frame.to_dict("records"):
        code = str(row.get("symbol") or row.get("ts_code") or "")[:6]
        industry = str(row.get("industry") or "").strip()
        if (
            len(code) == 6 and code.isdigit()
            and code.startswith(("0", "3", "6"))
            and industry and industry.lower() != "nan"
        ):
            sector_code = "ts_" + industry.lower().replace(" ", "_")
            values.append((
                trade_date, "tushare_industry", sector_code, industry,
                code, str(row.get("name") or code), "Tushare",
            ))
    with connection() as conn:
        with conn.cursor() as cur:
            execute_values(
                cur,
                """INSERT INTO sector_stock_membership_daily
                   (trade_date,sector_type,sector_code,sector_name,stock_code,
                    stock_name,source_type)
                   VALUES %s
                   ON CONFLICT(trade_date,sector_type,sector_code,stock_code)
                   DO UPDATE SET sector_name=EXCLUDED.sector_name,
                     stock_name=EXCLUDED.stock_name,source_type=EXCLUDED.source_type""",
                values,
                page_size=1000,
            )
        conn.commit()
    return len(values)


def daily_market(trade_date: date) -> dict[str, dict]:
    from core.tushare_proxy import get_proxy

    compact = trade_date.strftime("%Y%m%d")
    daily = get_proxy().daily(
        trade_date=compact, fields="ts_code,pct_chg,amount"
    )
    basic = get_proxy().daily_basic(
        trade_date=compact, fields="ts_code,turnover_rate"
    )
    output: dict[str, dict] = {}
    if daily is not None and not daily.empty:
        for row in daily.to_dict("records"):
            code = str(row.get("ts_code") or "")[:6]
            output[code] = {
                "pct_chg": row.get("pct_chg"),
                "market_amount": row.get("amount"),
            }
    if basic is not None and not basic.empty:
        for row in basic.to_dict("records"):
            output.setdefault(str(row.get("ts_code") or "")[:6], {})[
                "turnover_rate"
            ] = row.get("turnover_rate")
    return output


def _feature_from_row(row, trade_date: date, names: Mapping[str, str],
                      market_data: Mapping[str, Mapping], source: str,
                      scope: str, official: bool, run_id: str) -> dict:
    code = str(row[0])
    total, valid, zero, unresolved = map(int, row[1:5])
    values = [float(value or 0) for value in row[5:24]]
    (
        turnover, buy, sell, buy_count, sell_count, buy_volume, sell_volume,
        small_buy, small_sell, medium_buy, medium_sell, large_buy, large_sell,
        super_buy, super_sell, open30, morning, afternoon, close30,
    ) = values
    big_net = large_buy + super_buy - large_sell - super_sell
    super_net = super_buy - super_sell
    def event_datetime(value):
        if isinstance(value, datetime):
            return value
        if value is None:
            return None
        digits = "".join(ch for ch in str(value) if ch.isdigit()).zfill(9)
        try:
            return datetime.combine(
                trade_date,
                datetime.strptime(digits[:6], "%H%M%S").time(),
            ).replace(microsecond=int(digits[6:9]) * 1000)
        except (TypeError, ValueError):
            return None

    first_at = event_datetime(row[24])
    last_at = event_datetime(row[25])
    coverage = bool(last_at and last_at.time().replace(tzinfo=None) >= datetime.strptime("14:55", "%H:%M").time())
    status = "COMPLETE" if total > 0 and valid > 0 and coverage else (
        "MISSING_CLOSE" if total > 0 and not coverage else "DIRECTION_INVALID"
    )
    market = market_data.get(code, {})
    return {
        "trade_date": trade_date, "code": code,
        "stock_name": names.get(code, code),
        "market": "SH" if code.startswith("6") else "SZ",
        "source_type": source, "scope": scope, "is_official": official,
        "feature_version": FEATURE_VERSION, "run_id": run_id,
        "total_trade_count": total, "valid_direction_count": valid,
        "zero_order_no_count": zero, "unresolved_direction_count": unresolved,
        "total_turnover": turnover, "active_buy_amount": buy,
        "active_sell_amount": sell, "net_active_amount": buy - sell,
        "buy_amount_ratio": buy / max(1.0, buy + sell),
        "active_buy_count": int(buy_count), "active_sell_count": int(sell_count),
        "small_buy_amount": small_buy, "small_sell_amount": small_sell,
        "medium_buy_amount": medium_buy, "medium_sell_amount": medium_sell,
        "large_buy_amount": large_buy, "large_sell_amount": large_sell,
        "super_buy_amount": super_buy, "super_sell_amount": super_sell,
        "big_net_300k": big_net, "super_net_1m": super_net,
        "big_net_ratio": big_net / max(1.0, turnover),
        "super_net_ratio": super_net / max(1.0, turnover),
        "open_30m_net": open30, "morning_net": morning,
        "afternoon_net": afternoon, "close_30m_net": close30,
        "active_buy_vwap": buy / buy_volume if buy_volume else None,
        "active_sell_vwap": sell / sell_volume if sell_volume else None,
        "pct_chg": market.get("pct_chg"),
        "turnover_rate": market.get("turnover_rate"),
        "source_first_time": first_at, "source_last_time": last_at,
        "coverage_to_close": coverage,
        "direction_valid_ratio": valid / max(1, total),
        "completeness_status": status,
        "metadata": {"market_amount_tushare": market.get("market_amount")},
    }


def fetch_ch_stock_features(trade_date: date, codes: Sequence[str],
                            names: Mapping[str, str], run_id: str,
                            *, batch_size: int = 200) -> list[dict]:
    policy = QueryPolicy(
        batch_size=batch_size, max_execution_time=60,
        max_memory_usage=1_500_000_000, max_result_rows=batch_size * 2,
    )
    client = create_readonly_client(policy)
    market_data = daily_market(trade_date)
    output = []
    try:
        groups = split_by_market(codes)
        for market, sql in (("SH", SH_FEATURE_SQL), ("SZ", SZ_FEATURE_SQL)):
            rows = execute_days_batched(
                client, sql, trade_dates=[trade_date],
                codes=groups[market], policy=policy,
            )
            output.extend(
                _feature_from_row(
                    row, trade_date, names, market_data,
                    "ClickHouse", "FULL_MARKET", True, run_id,
                )
                for row in rows
            )
    finally:
        client.disconnect()
    return output


PG_POOL_SQL = """
WITH events AS (
  SELECT *,
    trade_time::bigint AS event_key
  FROM l2_trans
  WHERE trade_date=%s AND code=ANY(%s) AND bs_flag IN ('B','S')
)
SELECT code,count(*),
 count(*) FILTER (WHERE buy_no>0 AND sell_no>0 AND (
   (bs_flag='B' AND buy_no>sell_no) OR
   (bs_flag='S' AND buy_no<sell_no))),
 count(*) FILTER (WHERE COALESCE(buy_no,0)=0 OR COALESCE(sell_no,0)=0),
 count(*) FILTER (WHERE
   (buy_no>0 AND sell_no>0 AND buy_no=sell_no)
   OR (bs_flag='B' AND buy_no<sell_no)
   OR (bs_flag='S' AND buy_no>sell_no)),
 COALESCE(sum(trade_amount),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B' AND buy_no>0 AND sell_no>0 AND buy_no>sell_no),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S' AND buy_no>0 AND sell_no>0 AND buy_no<sell_no),0),
 count(*) FILTER (WHERE bs_flag='B' AND buy_no>0 AND sell_no>0 AND buy_no>sell_no),
 count(*) FILTER (WHERE bs_flag='S' AND buy_no>0 AND sell_no>0 AND buy_no<sell_no),
 COALESCE(sum(trade_volume) FILTER (WHERE bs_flag='B' AND buy_no>0 AND sell_no>0 AND buy_no>sell_no),0),
 COALESCE(sum(trade_volume) FILTER (WHERE bs_flag='S' AND buy_no>0 AND sell_no>0 AND buy_no<sell_no),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B' AND buy_no>sell_no AND trade_amount<100000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S' AND buy_no<sell_no AND trade_amount<100000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B' AND buy_no>sell_no AND trade_amount>=100000 AND trade_amount<300000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S' AND buy_no<sell_no AND trade_amount>=100000 AND trade_amount<300000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B' AND buy_no>sell_no AND trade_amount>=300000 AND trade_amount<1000000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S' AND buy_no<sell_no AND trade_amount>=300000 AND trade_amount<1000000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='B' AND buy_no>sell_no AND trade_amount>=1000000),0),
 COALESCE(sum(trade_amount) FILTER (WHERE bs_flag='S' AND buy_no<sell_no AND trade_amount>=1000000),0),
 COALESCE(sum(CASE WHEN bs_flag='B' AND buy_no>sell_no THEN trade_amount
                   WHEN bs_flag='S' AND buy_no<sell_no THEN -trade_amount ELSE 0 END)
   FILTER (WHERE event_key::bigint<100000000),0),
 COALESCE(sum(CASE WHEN bs_flag='B' AND buy_no>sell_no THEN trade_amount
                   WHEN bs_flag='S' AND buy_no<sell_no THEN -trade_amount ELSE 0 END)
   FILTER (WHERE event_key::bigint<113000000),0),
 COALESCE(sum(CASE WHEN bs_flag='B' AND buy_no>sell_no THEN trade_amount
                   WHEN bs_flag='S' AND buy_no<sell_no THEN -trade_amount ELSE 0 END)
   FILTER (WHERE event_key::bigint>=130000000),0),
 COALESCE(sum(CASE WHEN bs_flag='B' AND buy_no>sell_no THEN trade_amount
                   WHEN bs_flag='S' AND buy_no<sell_no THEN -trade_amount ELSE 0 END)
   FILTER (WHERE event_key::bigint>=143000000),0),
 min(event_key),max(event_key)
FROM events
GROUP BY code
"""


def fetch_pg_pool_features(trade_date: date, codes: Sequence[str],
                           names: Mapping[str, str], run_id: str) -> list[dict]:
    rows = fetchall_dict(
        "SELECT code FROM mqtt_subscription_pool ORDER BY position"
    )
    wanted = [row["code"] for row in rows if row["code"] in set(codes)]
    market_data = daily_market(trade_date)
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(PG_POOL_SQL, (trade_date, wanted))
            raw = cur.fetchall()
    return [
        _feature_from_row(
            row, trade_date, names, market_data,
            "PG_MQTT", "SUBSCRIPTION_POOL", False, run_id,
        )
        for row in raw
    ]


STOCK_COLUMNS = [
    "trade_date","code","stock_name","market","source_type","scope",
    "is_official","feature_version","run_id","total_trade_count",
    "valid_direction_count","zero_order_no_count","unresolved_direction_count",
    "total_turnover","active_buy_amount","active_sell_amount","net_active_amount",
    "buy_amount_ratio","active_buy_count","active_sell_count","small_buy_amount",
    "small_sell_amount","medium_buy_amount","medium_sell_amount",
    "large_buy_amount","large_sell_amount","super_buy_amount","super_sell_amount",
    "big_net_300k","super_net_1m","big_net_ratio","super_net_ratio",
    "open_30m_net","morning_net","afternoon_net","close_30m_net",
    "active_buy_vwap","active_sell_vwap","pct_chg","turnover_rate",
    "source_first_time","source_last_time","coverage_to_close",
    "direction_valid_ratio","completeness_status","metadata",
]


def upsert_stock_features(rows: Sequence[Mapping]) -> int:
    if not rows:
        return 0
    from psycopg2.extras import execute_values

    values = []
    for row in rows:
        values.append(tuple(
            json.dumps(row.get(key), ensure_ascii=False, default=str)
            if key == "metadata" else row.get(key)
            for key in STOCK_COLUMNS
        ))
    columns = ",".join(STOCK_COLUMNS)
    updates = ",".join(
        f"{column}=EXCLUDED.{column}"
        for column in STOCK_COLUMNS
        if column not in {"trade_date","code","source_type","feature_version"}
    )
    sql = f"""INSERT INTO stock_l2_daily_features({columns}) VALUES %s
              ON CONFLICT(trade_date,code,source_type,feature_version)
              DO UPDATE SET {updates},calculated_at=now()"""
    with connection() as conn:
        with conn.cursor() as cur:
            execute_values(cur, sql, values, page_size=500)
        conn.commit()
    return len(values)


def _sector_code(name: str, code: str | None) -> str:
    return (code or name).strip().lower().replace(" ", "_")


def build_sector_features(trade_date: date, source_type: str,
                          run_id: str) -> list[dict]:
    custom = fetchall_dict(
        """SELECT sector_name,sector_code,stock_code,stock_name
           FROM sector_stock_map WHERE is_active AND mapping_date<=%s""",
        (trade_date,),
    )
    mappings = [
        {**row, "sector_type": "custom"} for row in custom
    ] + fetchall_dict(
        """SELECT sector_type,sector_name,sector_code,stock_code,stock_name
           FROM sector_stock_membership_daily WHERE trade_date=%s""",
        (trade_date,),
    )
    stock_rows = fetchall_dict(
        """SELECT * FROM stock_l2_daily_features
           WHERE trade_date=%s AND source_type=%s AND feature_version=%s""",
        (trade_date, source_type, FEATURE_VERSION),
    )
    stocks = {row["code"]: row for row in stock_rows}
    grouped: dict[tuple[str,str,str], list[dict]] = {}
    member_counts: dict[tuple[str,str,str], set[str]] = {}
    for item in mappings:
        key = (
            item["sector_type"],
            _sector_code(item["sector_name"], item["sector_code"]),
            item["sector_name"],
        )
        member_counts.setdefault(key, set()).add(item["stock_code"])
        if item["stock_code"] in stocks:
            grouped.setdefault(key, []).append(stocks[item["stock_code"]])
    base = []
    for key, rows in grouped.items():
        sector_type, code, name = key
        turnover = sum(float(row["total_turnover"] or 0) for row in rows)
        net = sum(float(row["net_active_amount"] or 0) for row in rows)
        big = sum(float(row["big_net_300k"] or 0) for row in rows)
        super_net = sum(float(row["super_net_1m"] or 0) for row in rows)
        positives = [max(0.0, float(row["big_net_300k"] or 0)) for row in rows]
        positive_total = sum(positives)
        shares = [value / positive_total for value in positives if value > 0] if positive_total else []
        ordered = sorted(rows, key=lambda row: float(row["big_net_300k"] or 0), reverse=True)
        leader = max(rows, key=lambda row: float(row["big_net_ratio"] or -999))
        ratios = [float(row["big_net_ratio"] or 0) for row in rows]
        complete = sum(row["completeness_status"] == "COMPLETE" for row in rows)
        coverage = len(rows) / max(1, len(member_counts[key]))
        base.append({
            "trade_date": trade_date, "sector_type": sector_type,
            "sector_code": code, "sector_name": name, "source_type": source_type,
            "feature_version": FEATURE_VERSION, "run_id": run_id,
            "member_count": len(member_counts[key]), "data_member_count": len(rows),
            "complete_member_count": complete, "coverage_ratio": coverage,
            "total_turnover": turnover, "net_active_amount": net,
            "big_net_amount": big, "super_net_amount": super_net,
            "net_active_ratio": net / max(1.0, turnover),
            "big_net_ratio": big / max(1.0, turnover),
            "positive_member_count": sum(float(row["big_net_300k"] or 0) > 0 for row in rows),
            "negative_member_count": sum(float(row["big_net_300k"] or 0) < 0 for row in rows),
            "positive_member_ratio": sum(value > 0 for value in positives) / max(1, len(rows)),
            "top1_concentration": sum(sorted(shares, reverse=True)[:1]),
            "top3_concentration": sum(sorted(shares, reverse=True)[:3]),
            "top5_concentration": sum(sorted(shares, reverse=True)[:5]),
            "hhi_concentration": sum(value * value for value in shares),
            "leader_code": leader["code"], "leader_name": leader["stock_name"],
            "leader_big_net_ratio": float(leader["big_net_ratio"] or 0),
            "leader_relative_strength": float(leader["big_net_ratio"] or 0) - statistics.median(ratios),
            "completeness_status": "COMPLETE" if coverage >= .8 and complete / max(1,len(rows)) >= .8 else "PARTIAL",
            "metadata": {"top3_codes":[row["code"] for row in ordered[:3]]},
        })
    history = fetchall_dict(
        """SELECT sector_type,sector_code,trade_date,sector_rank,big_net_ratio
           FROM sector_l2_daily_features
           WHERE source_type=%s AND feature_version=%s AND trade_date<%s
           ORDER BY sector_type,sector_code,trade_date DESC""",
        (source_type, FEATURE_VERSION, trade_date),
    )
    by_sector: dict[tuple[str,str],list[dict]] = {}
    for row in history:
        key = (row["sector_type"], row["sector_code"])
        if len(by_sector.setdefault(key, [])) < 5:
            by_sector[key].append(row)

    for item in base:
        prior = by_sector.get((item["sector_type"], item["sector_code"]), [])
        flows = [item["big_net_ratio"]] + [float(x["big_net_ratio"] or 0) for x in prior]
        item["inflow_days_3d"] = sum(x > 0 for x in flows[:3])
        item["inflow_days_5d"] = sum(x > 0 for x in flows[:5])
        breadth = float(item["positive_member_ratio"] or 0)
        concentration_penalty = max(0.0, float(item["top3_concentration"] or 0) - .7)
        # Raw flow ratios over-rank tiny sectors. Shrink noisy ratios until both
        # the member sample and turnover are large enough, then blend breadth
        # and short persistence. Custom themes intentionally need fewer names.
        member_target = 5.0 if item["sector_type"] == "custom" else 20.0
        member_reliability = min(1.0, (item["data_member_count"] / member_target) ** .5)
        turnover_reliability = min(1.0, (item["total_turnover"] / 5_000_000_000) ** .5)
        reliability = member_reliability * turnover_reliability
        persistence = item["inflow_days_3d"] / 3.0
        item["rotation_score"] = (
            item["big_net_ratio"] * 100 * reliability
            + (breadth - .5) * 20
            + (persistence - .5) * 6
            - concentration_penalty * 10
        )
        item["metadata"].update({
            "ranking_reliability": reliability,
            "member_reliability": member_reliability,
            "turnover_reliability": turnover_reliability,
        })
        item["rotation_state"] = (
            "ACCELERATING" if item["big_net_ratio"] > 0 and breadth >= .6 and item["inflow_days_3d"] >= 2
            else "CONCENTRATED" if item["big_net_ratio"] > 0 and item["top3_concentration"] >= .8
            else "INFLOW" if item["big_net_ratio"] > 0
            else "OUTFLOW"
        )

    # Rank independently inside each taxonomy after the robust score is known.
    base.sort(key=lambda item: (
        item["sector_type"], -item["rotation_score"], item["sector_code"]
    ))
    ranks: dict[str,int] = {}
    for item in base:
        ranks[item["sector_type"]] = ranks.get(item["sector_type"], 0) + 1
        rank = ranks[item["sector_type"]]
        item["sector_rank"] = rank
        prior = by_sector.get((item["sector_type"], item["sector_code"]), [])
        def delta(index):
            return (
                int(prior[index]["sector_rank"]) - rank
                if len(prior) > index and prior[index]["sector_rank"] else None
            )
        item["rank_change_1d"], item["rank_change_3d"], item["rank_change_5d"] = (
            delta(0), delta(2), delta(4)
        )
    return base


SECTOR_COLUMNS = [
    "trade_date","sector_type","sector_code","sector_name","source_type",
    "feature_version","run_id","member_count","data_member_count",
    "complete_member_count","coverage_ratio","total_turnover","net_active_amount",
    "big_net_amount","super_net_amount","net_active_ratio","big_net_ratio",
    "positive_member_count","negative_member_count","positive_member_ratio",
    "top1_concentration","top3_concentration","top5_concentration",
    "hhi_concentration","leader_code","leader_name","leader_big_net_ratio",
    "leader_relative_strength","sector_rank","rank_change_1d","rank_change_3d",
    "rank_change_5d","inflow_days_3d","inflow_days_5d","rotation_score",
    "rotation_state","completeness_status","metadata",
]


def upsert_sector_features(rows: Sequence[Mapping]) -> int:
    if not rows:
        return 0
    from psycopg2.extras import execute_values
    values = [tuple(
        json.dumps(row.get(key), ensure_ascii=False, default=str)
        if key == "metadata" else row.get(key)
        for key in SECTOR_COLUMNS
    ) for row in rows]
    columns = ",".join(SECTOR_COLUMNS)
    updates = ",".join(
        f"{column}=EXCLUDED.{column}" for column in SECTOR_COLUMNS
        if column not in {"trade_date","sector_type","sector_code","source_type","feature_version"}
    )
    sql = f"""INSERT INTO sector_l2_daily_features({columns}) VALUES %s
              ON CONFLICT(trade_date,sector_type,sector_code,source_type,feature_version)
              DO UPDATE SET {updates},calculated_at=now()"""
    with connection() as conn:
        with conn.cursor() as cur:
            execute_values(cur, sql, values, page_size=200)
        conn.commit()
    return len(values)
