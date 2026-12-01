# -*- coding: utf-8 -*-
"""Safety validation before ClickHouse-to-PG L2 repair."""
from __future__ import annotations

from datetime import date

from core.ch_query_gateway import QueryPolicy, create_readonly_client
from core.l2_pg import fetchone
from core.mqtt_config import get_subscription_snapshot


def _client():
    return create_readonly_client(
        QueryPolicy(
            batch_size=4,
            max_execution_time=45,
            max_result_rows=16,
        )
    )


def validate_sample(date_str: str | None = None) -> dict:
    """Verify schema/price scale; count gaps are repair targets, not failures."""
    date_str = date_str or date.today().isoformat()
    pool = get_subscription_snapshot().stocks
    sh = next((code for code in pool if code.startswith("6")), None)
    sz = next((code for code in pool if not code.startswith("6")), None)
    samples = [code for code in (sh, sz, *pool) if code][:4]
    samples = list(dict.fromkeys(samples))
    details, issues = [], []
    comparable = 0
    ch = _client()
    try:
        for code in samples:
            local_count, local_avg = fetchone(
                """
                SELECT COUNT(*),AVG(trade_price) FROM l2_trans
                WHERE code=%s AND trade_date=%s AND bs_flag IN ('B','S')
                """,
                (code, date_str),
            )
            if code.startswith("6"):
                table, price, time_col = "ngts_tick", "Price", "TickTime"
                event_filter = "TickType='T'"
            else:
                table, price, time_col = "trans", "TradePrice", "TradeTime"
                event_filter = "ExecType='1'"
            try:
                ch_count, ch_avg = ch.execute(
                    f"""
                    SELECT count(),avg({price}) FROM {table}
                    PREWHERE TradeDate=toDate(%(date)s)
                    WHERE SecurityID=%(code)s AND {event_filter}
                      AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo
                      AND {price}>0
                    """,
                    {"code": code, "date": date_str},
                )[0]
            except Exception as exc:
                issues.append(f"{code}: ClickHouse query failed: {exc}")
                continue
            if not ch_count:
                details.append(f"{code}: CH empty")
                continue
            if local_count and local_avg and ch_avg:
                comparable += 1
                deviation = abs(float(local_avg)-float(ch_avg))/float(ch_avg)
                details.append(
                    f"{code}: rows PG={local_count} CH={ch_count}; "
                    f"avg deviation={deviation:.3%}"
                )
                # MQTT may cover only part of the session; this guard detects
                # unit/decimal errors, not ordinary intraday price movement.
                if deviation > 0.10:
                    issues.append(f"{code}: price scale deviation {deviation:.3%}")
            else:
                details.append(
                    f"{code}: PG empty, CH={ch_count}; eligible for repair"
                )
    finally:
        ch.disconnect()
    passed = comparable >= 1 and not issues
    return {
        "passed": passed,
        "sample_count": len(samples),
        "comparable_count": comparable,
        "issue_count": len(issues),
        "results": details,
        "issues": issues,
        "message": "validation passed" if passed else "validation failed",
    }


def push_validation_failure(validation):
    return validation
