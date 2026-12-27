# -*- coding: utf-8 -*-
"""Read-only sample metrics for shadow research; never changes production rules."""
from __future__ import annotations

import json
import sqlite3
import statistics
from datetime import datetime
from pathlib import Path

from core.outcome_backfill import NET_RETURN_BASIS, estimated_open_close_change
from core.signal_event_store import DEFAULT_DB


def _metrics(values: list[float], min_samples: int) -> dict:
    if not values:
        return {"samples": 0, "eligible_for_review": False}
    return {
        "samples": len(values),
        "mean_net_return": round(statistics.fmean(values), 4),
        "median_net_return": round(statistics.median(values), 4),
        "win_rate": round(sum(value > 0 for value in values) / len(values), 4),
        "eligible_for_review": len(values) >= min_samples,
    }


def build_shadow_report(
    db_path: str = DEFAULT_DB,
    output_path: str = "./data/research/shadow_metrics.json",
    min_samples: int = 30,
) -> dict:
    target = Path(output_path)
    if target.resolve() == Path(db_path).resolve() or (
        target.exists() and Path(db_path).exists() and target.samefile(db_path)
    ):
        raise ValueError("report output must differ from the signal database")
    if type(min_samples) is not int or min_samples < 1:
        raise ValueError("min_samples must be a positive integer")
    if str(db_path).replace("\\", "/").lower() == DEFAULT_DB.lower():
        from core.signal_event_store import connect
        db = connect(db_path)
    else:
        db = sqlite3.connect(db_path, timeout=30); db.row_factory = sqlite3.Row
    try:
        exists = True if str(db_path).replace("\\", "/").lower() == DEFAULT_DB.lower() else db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_events'"
        ).fetchone()
        rows = [] if not exists else db.execute(
            """SELECT e.trade_date,e.code,e.event_type,e.rank_in_pool,o.result_date,
                      o.next_open,o.next_close,o.estimated_fees,o.estimated_slippage,
                      o.tradable_at_open
               FROM signal_events e JOIN signal_outcomes o ON o.signal_id=e.signal_id
               WHERE e.data_quality_passed=1
                 AND o.status IN ('partial','complete') AND o.error IS NULL
                 AND o.result_date > e.trade_date"""
        ).fetchall()
    finally:
        db.close()
    groups: dict[str, list[float]] = {"all": [], "top2": [], "strong_threshold": [], "closing": []}
    # Each tag creates its own ledger row. A stock-day is one observation per
    # group, even if the stock qualified for multiple tags or was reranked.
    evidence = {}
    memberships = {}
    excluded = set()
    for row in rows:
        key = (row["trade_date"], row["code"])
        observation = (row["tradable_at_open"], row["result_date"], row["next_open"], row["next_close"],
                       row["estimated_fees"], row["estimated_slippage"])
        if evidence.setdefault(key, observation) != observation:
            excluded.add(key)
        labels = memberships.setdefault(key, {"all"})
        if row["rank_in_pool"] in (1, 2):
            labels.add("top2")
        if row["event_type"] in ("strong_threshold", "closing"):
            labels.add(row["event_type"])
    for key, observation in evidence.items():
        # Compare eligibility across tags before dropping non-tradable observations.
        if key in excluded or observation[0] != 1:
            continue
        try:
            # Older ledgers included the overnight gap. Never mix stored bases.
            value = estimated_open_close_change(*observation[2:])
        except ValueError:
            excluded.add(key)
            continue
        for label in memberships[key]:
            groups[label].append(value)
    payload = {
        "schema_version": 2,
        "sample_unit": "stock_per_signal_date",
        "net_return_basis": NET_RETURN_BASIS,
        "invalid_or_conflicting_stock_days": len(excluded),
        "shadow_only": True,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "min_samples": min_samples,
        "groups": {name: _metrics(values, min_samples) for name, values in groups.items()},
        "production_change_authorized": False,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload
