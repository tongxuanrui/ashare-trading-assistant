# -*- coding: utf-8 -*-
"""MQTT observation-pool priorities outside the locked v5.2 engine.

The pool has two layers:
1. protected observations: live holdings plus manually locked core stocks;
2. dynamic observations: CH discovery re-ranked with already-produced v5.2
   history and the latest pma20 value.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import hashlib
from typing import Mapping, Sequence

from core.ch_mainboard_universe import bare_code
from core.l2_pg import connection, fetchall_dict


LOCKED_POOL_DDL = """
CREATE TABLE IF NOT EXISTS pool_locked_codes (
    code text PRIMARY KEY,
    name text NOT NULL DEFAULT '',
    priority integer NOT NULL DEFAULT 100,
    reason text NOT NULL DEFAULT 'manual_core',
    enabled boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now()
)
"""

MAX_PROTECTED_STOCKS = 200
SUBSCRIPTION_POOL_SIZE = 100


def ensure_locked_pool_table() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(LOCKED_POOL_DDL)


def load_protected_stocks() -> list[dict]:
    """Return holdings first, followed by enabled manual core stocks."""
    ensure_locked_pool_table()
    rows = fetchall_dict(
        """
        WITH protected AS (
          SELECT split_part(code,'.',1) AS code,
                 COALESCE(name,'') AS name,
                 0 AS source_order, 0 AS priority,
                 'current_holding' AS reason
          FROM current_holdings
          WHERE shares>0
          UNION ALL
          SELECT split_part(code,'.',1),COALESCE(name,''),
                 1,priority,COALESCE(NULLIF(reason,''),'manual_core')
          FROM pool_locked_codes
          WHERE enabled
        ),
        dedup AS (
          SELECT code,name,reason,source_order,priority,
                 ROW_NUMBER() OVER (
                   PARTITION BY code ORDER BY source_order,priority,code
                 ) AS rn
          FROM protected
          WHERE code ~ '^[0-9]{6}$'
        )
        SELECT code,name,reason
        FROM dedup WHERE rn=1
        ORDER BY source_order,priority,code
        """
    )
    return [
        {"code": bare_code(row["code"]), "name": row["name"], "reason": row["reason"]}
        for row in rows
    ]


def load_disabled_locked_codes() -> set[str]:
    """Return soft-deleted locked codes that must not remain subscribed."""
    ensure_locked_pool_table()
    rows = fetchall_dict(
        """
        SELECT split_part(code,'.',1) AS code
        FROM pool_locked_codes
        WHERE NOT enabled
        """
    )
    return {
        normalized
        for row in rows
        if (normalized := bare_code(row["code"]))
    }


def load_recent_subscription_candidates(limit_snapshots: int = 20) -> list[str]:
    """Return recent complete pool members for deterministic gap recovery."""
    rows = fetchall_dict(
        """
        WITH recent_complete AS (
          SELECT snapshot_id,max(captured_at) AS captured_at
          FROM mqtt_subscription_pool_history
          GROUP BY snapshot_id
          HAVING count(*)=%s
          ORDER BY captured_at DESC,snapshot_id DESC
          LIMIT %s
        )
        SELECT history.code
        FROM recent_complete
        JOIN mqtt_subscription_pool_history AS history USING(snapshot_id)
        ORDER BY recent_complete.captured_at DESC,
                 recent_complete.snapshot_id DESC,history.position
        """,
        (SUBSCRIPTION_POOL_SIZE, int(limit_snapshots)),
    )
    return [
        normalized
        for row in rows
        if (normalized := bare_code(row["code"]))
    ]


def _build_reconciled_codes(
    protected: Sequence[str],
    current: Sequence[str],
    blocked: set[str],
    fallback: Sequence[str],
) -> list[str]:
    """Build the exact pool while excluding soft-deleted non-holdings."""
    protected_codes = {
        normalized for code in protected if (normalized := bare_code(code))
    }
    desired: list[str] = []
    for code in list(protected) + list(current) + list(fallback):
        normalized = bare_code(code)
        if (
            not normalized
            or normalized in desired
            or (normalized in blocked and normalized not in protected_codes)
        ):
            continue
        desired.append(normalized)
        if len(desired) == SUBSCRIPTION_POOL_SIZE:
            break
    return desired


def reconcile_protected_subscription_pool():
    """Promote protected stocks and evict only from the current pool tail.

    This is intentionally idempotent.  Editing ``pool_locked_codes`` does not
    create another MQTT client: the sole production client polls, publishes a
    new authoritative PG revision only when membership/order changed, then its
    normal diff-sync unsubscribes removed topics before subscribing additions.
    """
    from core.mqtt_config import (
        get_subscription_snapshot,
        publish_subscription_pool,
    )

    protected = [item["code"] for item in load_protected_stocks()]
    if len(protected) > MAX_PROTECTED_STOCKS:
        raise RuntimeError(
            f"protected pool safety limit exceeded: "
            f"{len(protected)}/{MAX_PROTECTED_STOCKS}"
        )
    current = get_subscription_snapshot()
    # A disabled locked code is an explicit subscription exclusion. Holdings
    # override that exclusion because live risk monitoring has priority.
    blocked = load_disabled_locked_codes() - set(protected)
    desired = _build_reconciled_codes(
        protected,
        current.stocks,
        blocked,
        load_recent_subscription_candidates(),
    )
    if len(desired) != SUBSCRIPTION_POOL_SIZE:
        raise RuntimeError(f"cannot reconcile exact subscription pool: {len(desired)}/100")
    if tuple(desired) == current.stocks:
        return current
    digest = hashlib.sha256(",".join(desired).encode("ascii")).hexdigest()[:8]
    revision = f"locked-auto-{datetime.now():%Y%m%d%H%M%S}-{digest}"
    return publish_subscription_pool(desired, revision)


def _v52_observations(codes: Sequence[str], days: int = 5) -> dict[str, list[dict]]:
    normalized = sorted({bare_code(code) for code in codes if bare_code(code)})
    if not normalized:
        return {}
    rows = fetchall_dict(
        """
        WITH complete AS (
          SELECT split_part(stock_code,'.',1) AS code,v5_score,ts,id,
                 (v5_raw_json->>'pma20')::double precision AS pma20,
                 (v5_raw_json->>'l2_date')::date AS score_date
          FROM analysis_trail
          WHERE v5_score>0
            AND v5_raw_json ? 'pma20'
            AND COALESCE(v5_raw_json->>'l2_date','')
                ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND split_part(stock_code,'.',1)=ANY(%s)
        ),
        daily AS (
          SELECT *,ROW_NUMBER() OVER (
            PARTITION BY code,score_date ORDER BY ts DESC,id DESC
          ) AS same_day_rank
          FROM complete
        ),
        numbered AS (
          SELECT *,ROW_NUMBER() OVER (
            PARTITION BY code ORDER BY score_date DESC
          ) AS day_rank
          FROM daily WHERE same_day_rank=1
        )
        SELECT code,v5_score,pma20,score_date
        FROM numbered
        WHERE day_rank<=%s
        ORDER BY code,score_date
        """,
        (normalized, int(days)),
    )
    result: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        result[str(row["code"])].append(row)
    return dict(result)


def rerank_for_observation_pool(candidates: Sequence[Mapping]) -> list[dict]:
    """Blend CH discovery with v5.2 result history without changing v5.2.

    CH remains the broad-market discovery signal.  Existing v5.2 observations
    add preference for strong, steadily rising scores near MA20. Missing v5.2
    history is neutral rather than a veto, avoiding a circular subscription
    dependency.
    """
    copied = [dict(item) for item in candidates]
    observations = _v52_observations([item.get("code") for item in copied])
    date_windows = [
        tuple(str(row.get("score_date") or "")[:10] for row in history)
        for history in observations.values()
        if len(history) == 5 and all(row.get("score_date") for row in history)
    ]
    expected_dates = (
        list(Counter(date_windows).most_common(1)[0][0])
        if date_windows else []
    )
    for item in copied:
        code = bare_code(item.get("code"))
        history = observations.get(code, [])
        scores = [float(row["v5_score"]) for row in history]
        dates = [str(row.get("score_date") or "")[:10] for row in history]
        current = scores[-1] if scores else 50.0
        gain = scores[-1] - scores[0] if len(scores) >= 3 else 0.0
        rising_steps = (
            sum(1 for left, right in zip(scores, scores[1:]) if right >= left)
            if len(scores) >= 3 else 0
        )
        deltas = [
            right - left for left, right in zip(scores, scores[1:])
        ]
        pullbacks = [
            (index, delta)
            for index, delta in enumerate(deltas)
            if delta < 0
        ]
        x_mean = (len(scores) - 1) / 2 if scores else 0.0
        y_mean = sum(scores) / len(scores) if scores else 0.0
        denominator = sum(
            (index - x_mean) ** 2 for index in range(len(scores))
        )
        slope = (
            sum(
                (index - x_mean) * (value - y_mean)
                for index, value in enumerate(scores)
            ) / denominator
            if denominator else 0.0
        )
        complete = len(scores) == 5 and dates == expected_dates
        repaired = (
            not pullbacks
            or (
                pullbacks[0][0] < len(deltas) - 1
                and scores[-1] >= max(scores[:pullbacks[0][0] + 1])
            )
        )
        bullish = bool(
            complete
            and scores[-1] >= 60.0
            and scores[-1] > scores[0]
            and slope > 0
            and len(pullbacks) <= 1
            and (not pullbacks or abs(pullbacks[0][1]) <= 8.0)
            and repaired
        )
        bearish = bool(
            complete
            and scores[-1] < scores[0]
            and slope < 0
            and sum(1 for delta in deltas if delta < 0) >= 2
        )
        trend = max(0.0, min(100.0, 50.0 + gain * 5.0 + rising_steps * 8.0))
        pma20 = float(history[-1]["pma20"]) if history else None
        # Best observation zone is close to MA20. Far above MA20 is chasing;
        # far below it is weakness, not "low position".
        low_position = (
            max(0.0, 100.0 - abs(pma20 - 1.0) * 8.0)
            if pma20 is not None else 50.0
        )
        ch_score = float(item.get("score") or 0.0)
        features = item.get("features") or {}
        ch_confirmed = bool(
            features.get("active_buy_available")
            and float(features.get("main_ratio_1d") or 0.0) > 0
            and float(features.get("main_ratio_3d") or 0.0) > 0
            and float(features.get("active_buy_ratio") or 0.0) >= 0.50
        )
        pool_bullish = bool(
            bullish
            and pma20 is not None
            and abs(pma20) <= 5.0
            and ch_confirmed
        )
        momentum_3d = float(features.get("momentum_3d") or 0.0)
        discovery_bullish = bool(
            features.get("active_buy_available")
            and float(features.get("main_ratio_1d") or 0.0) > 0
            and float(features.get("main_ratio_3d") or 0.0) > 0
            and float(features.get("main_ratio_5d") or 0.0) > 0
            and float(features.get("positive_days_5d") or 0.0) >= 0.60
            and float(features.get("active_buy_ratio") or 0.0) >= 0.52
            and -3.0 <= momentum_3d <= 8.0
        )
        discovery_weak = bool(
            bearish
            or float(features.get("main_ratio_1d") or 0.0) < 0
            or float(features.get("main_ratio_3d") or 0.0) < 0
            or (
                features.get("active_buy_available")
                and float(features.get("active_buy_ratio") or 0.0) < 0.48
            )
            or float(features.get("positive_days_5d") or 0.0) < 0.40
        )
        composite = (
            ch_score * 0.55
            + current * 0.20
            + trend * 0.15
            + low_position * 0.10
        )
        item["pool_score"] = round(composite, 6)
        item["pool_factors"] = {
            "ch_score": ch_score,
            "v52_score": current,
            "v52_gain": gain,
            "v52_days": len(scores),
            "pma20": pma20,
            "v52_scores": scores,
            "v52_dates": dates,
            "v52_complete": complete,
            "v52_slope": round(slope, 4),
            "v52_bullish": bullish,
            "v52_bearish": bearish,
            "ch_bullish_confirmed": ch_confirmed,
            "pool_bullish": pool_bullish,
            "discovery_bullish": discovery_bullish,
            "discovery_weak": discovery_weak,
        }
    copied.sort(key=lambda item: (-item["pool_score"], bare_code(item.get("code"))))
    for position, item in enumerate(copied, 1):
        item["rank"] = position
    return copied
