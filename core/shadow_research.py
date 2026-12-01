# -*- coding: utf-8 -*-
"""Read-only sample metrics for shadow research; never changes production rules."""
from __future__ import annotations

import json
import math
import sqlite3
import statistics
from datetime import datetime
from pathlib import Path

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
            """SELECT e.event_type,e.rank_in_pool,e.score,o.net_return
               FROM signal_events e JOIN signal_outcomes o ON o.signal_id=e.signal_id
               WHERE o.net_return IS NOT NULL AND o.tradable_at_open=1"""
        ).fetchall()
    finally:
        db.close()
    groups: dict[str, list[float]] = {"all": [], "top2": [], "strong_threshold": [], "closing": []}
    for row in rows:
        value = float(row["net_return"]); groups["all"].append(value)
        if row["rank_in_pool"] is not None and int(row["rank_in_pool"]) <= 2:
            groups["top2"].append(value)
        if row["event_type"] in groups:
            groups[row["event_type"]].append(value)
    payload = {
        "schema_version": 1,
        "shadow_only": True,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "min_samples": min_samples,
        "groups": {name: _metrics(values, min_samples) for name, values in groups.items()},
        "production_change_authorized": False,
    }
    target = Path(output_path); target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload
