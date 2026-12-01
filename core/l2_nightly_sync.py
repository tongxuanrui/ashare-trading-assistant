# -*- coding: utf-8 -*-
"""Nightly ClickHouse-to-PostgreSQL L2 repair."""
from __future__ import annotations

from datetime import date, datetime

from core.ch_backfill_l2 import backfill_date, backfill_trans_date
from core.l2_pre_sync_validate import validate_sample
from core.notification_gateway import enqueue_webhook

WEBHOOK = None


def run_nightly_sync(trade_date: str | None = None) -> dict:
    trade_date = trade_date or date.today().isoformat()
    validation = validate_sample(trade_date)
    if not validation["passed"]:
        return {
            "synced": 0,
            "trans_synced": 0,
            "order_synced": 0,
            "validation": "failed",
            "issues": validation.get("issues", []),
        }

    trans_synced = backfill_trans_date(trade_date)
    order_synced = backfill_date(trade_date)
    total = trans_synced + order_synced
    message = (
        f"L2 PG nightly repair {trade_date}: "
        f"trans +{trans_synced:,}, order +{order_synced:,}"
    )
    try:
        enqueue_webhook(
            WEBHOOK,
            json={"msg_type": "text", "content": {"text": message}},
            source=__name__,
        )
    except Exception:
        pass
    return {
        "synced": total,
        "trans_synced": trans_synced,
        "order_synced": order_synced,
        "validation": "passed",
        "completed_at": datetime.now().isoformat(timespec="seconds"),
    }


if __name__ == "__main__":
    print(run_nightly_sync())
