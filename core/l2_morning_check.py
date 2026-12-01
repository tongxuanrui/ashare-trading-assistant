# -*- coding: utf-8 -*-
"""Morning confirmation for the PG-backed L2 service."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from core.l2_pg import fetchone
from core.mqtt_config import get_subscription_snapshot

HEALTH_PATH = Path("./logs/l2_nats_health.json")


def check_l2_and_push():
    from core.feishu_bot import send_text_message

    today = date.today().isoformat()
    pool_count = len(get_subscription_snapshot().stocks)
    trans_count = fetchone(
        "SELECT COUNT(*) FROM l2_trans WHERE trade_date=%s", (today,)
    )[0]
    order_count = fetchone(
        "SELECT COUNT(*) FROM l2_order WHERE trade_date=%s", (today,)
    )[0]
    health = {}
    if HEALTH_PATH.exists():
        health = json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    message = (
        f"[l2_morning] {today}\n"
        f"PG订阅池: {pool_count}只 | NATS: {health.get('status','UNKNOWN')}\n"
        f"今日逐笔: {trans_count:,} | 委托: {order_count:,}"
    )
    send_text_message(message)
    return pool_count == 100


if __name__ == "__main__":
    check_l2_and_push()
