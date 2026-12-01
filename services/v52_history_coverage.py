"""Keep historical v5.2 observations complete for the authoritative stock pool.

This service is an adapter around ``services.v52_daily_snapshot``.  It never
changes the locked scoring engine.  New fixed-pool stocks remain subscribed to
MQTT immediately, but are marked PENDING for trend decisions until enough
historical score sessions have been reconstructed.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, time as dt_time
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from core.l2_pg import connection, fetchall_dict
from services.v52_daily_snapshot import (
    PIPELINE_VERSION,
    load_pool,
    produce_historical,
    producer_lock,
    verify_locked_engine,
)

DEFAULT_HISTORY_DAYS = 30
MIN_TREND_DAYS = 5
AB_RECENT_DAYS = 3
DEFAULT_USABLE_DAYS = 20
ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_DIR = ROOT / "data" / "v52_daily" / "archive"


def ensure_schema() -> None:
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS v52_history_coverage (
              code text PRIMARY KEY, stock_name text NOT NULL DEFAULT '',
              pool_scope text NOT NULL DEFAULT 'locked',
              required_days integer NOT NULL DEFAULT 20,
              complete_days integer NOT NULL DEFAULT 0,
              first_score_date date, last_score_date date,
              missing_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
              eligibility_status text NOT NULL DEFAULT 'PENDING',
              last_attempt_at timestamptz, last_error text,
              updated_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        cur.execute(
            """CREATE INDEX IF NOT EXISTS idx_v52_history_coverage_status
               ON v52_history_coverage(eligibility_status,complete_days,code)"""
        )
        cur.execute(
            """ALTER TABLE v52_history_coverage
               ADD COLUMN IF NOT EXISTS recent_required_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
               ADD COLUMN IF NOT EXISTS recent_missing_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
               ADD COLUMN IF NOT EXISTS unscorable_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
               ADD COLUMN IF NOT EXISTS ab_eligible boolean NOT NULL DEFAULT false"""
        )


def target_dates(days: int = DEFAULT_HISTORY_DAYS) -> list[str]:
    rows = fetchall_dict(
        """SELECT DISTINCT trade_date
           FROM l2_feature_runs
           WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
             AND status='ready' AND complete_ratio>=0.96
           ORDER BY trade_date DESC LIMIT %s""",
        (max(MIN_TREND_DAYS, int(days)),),
    )
    return [row["trade_date"].isoformat() for row in reversed(rows)]


def locked_stocks() -> list[dict]:
    return fetchall_dict(
        """SELECT code,name FROM pool_locked_codes
           WHERE enabled ORDER BY priority,code"""
    )


def mqtt_pool_stocks() -> list[dict]:
    """Return the exact authoritative MQTT subscription pool in pool order."""
    universe, names = load_pool()
    rows = [
        {"code": str(code)[:6], "name": names.get(str(code)[:6], str(code)[:6])}
        for code in universe.codes
    ]
    if len(rows) != 100:
        raise RuntimeError(f"authoritative MQTT pool is not exactly 100 stocks: {len(rows)}")
    unresolved = [str(row["code"]) for row in rows if not row.get("name") or row["name"] == row["code"]]
    if unresolved:
        raise RuntimeError(f"MQTT pool stock names missing: {unresolved}")
    return rows


def trend_reserve_stocks() -> list[dict]:
    """Return only pure active CH reserve stocks outside protected pools."""
    return fetchall_dict(
        """SELECT w.code,w.name FROM watchlist w
           LEFT JOIN mqtt_subscription_pool m USING(code)
           LEFT JOIN pool_locked_codes l ON l.code=w.code AND l.enabled
           WHERE w.is_active AND w.pool_type='ch_trend_reserve'
             AND m.code IS NULL AND l.code IS NULL
           ORDER BY w.code"""
    )


def scope_stocks(scope: str) -> list[dict]:
    if scope == "locked":
        return locked_stocks()
    if scope == "mqtt":
        return mqtt_pool_stocks()
    if scope == "reserve":
        return trend_reserve_stocks()
    raise ValueError(f"unsupported history coverage scope: {scope}")


def score_dates(codes: Sequence[str], dates: Sequence[str]) -> dict[str, set[str]]:
    if not codes or not dates:
        return {code: set() for code in codes}
    rows = fetchall_dict(
        """SELECT split_part(stock_code,'.',1) AS code,
                  v5_raw_json->>'l2_date' AS score_date
           FROM analysis_trail
           WHERE pipeline_version=%s
             AND split_part(stock_code,'.',1)=ANY(%s)
             AND v5_raw_json->>'l2_date'=ANY(%s)
           GROUP BY split_part(stock_code,'.',1),v5_raw_json->>'l2_date'""",
        (PIPELINE_VERSION, list(codes), list(dates)),
    )
    result = {code: set() for code in codes}
    for row in rows:
        if row.get("score_date"):
            result.setdefault(row["code"], set()).add(row["score_date"])
    return result


def engine_excluded_dates(
    codes: Sequence[str], dates: Sequence[str], *, scope: str = "locked"
) -> dict[str, set[str]]:
    """Dates where inputs passed but the locked engine intentionally emitted no row.

    Such dates must remain unavailable to AB, but repeatedly replaying them
    cannot create a score and wastes ClickHouse capacity.
    """
    output = {code: set() for code in codes}
    for iso in dates:
        compact = iso.replace("-", "")
        prefix = (
            "v52_locked_" if scope == "locked"
            else "v52_reserve_" if scope == "reserve"
            else "v52_"
        )
        path = ARCHIVE_DIR / f"{prefix}{compact}_close.json"
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        quality = payload.get("quality") or {}
        if not quality.get("quality_passed"):
            continue
        evidence = quality.get("per_code") or {}
        result_codes = set(quality.get("result_codes") or [])
        for code in codes:
            if code in evidence and evidence[code].get("passed") and code not in result_codes:
                output[code].add(iso)
    return output


def build_coverage(
    stocks: Sequence[Mapping], dates: Sequence[str], existing: Mapping[str, set[str]],
    excluded: Mapping[str, set[str]] | None = None,
) -> list[dict]:
    expected = set(dates)
    recent_required = list(dates[-AB_RECENT_DAYS:])
    recent_expected = set(recent_required)
    output = []
    for stock in stocks:
        code = str(stock["code"])[:6]
        present = expected & set(existing.get(code, set()))
        missing = sorted(expected - present)
        complete = len(present)
        recent_missing = sorted(recent_expected - present)
        unscorable = sorted(set(excluded.get(code, set()) if excluded else set()) & expected)
        retry_missing = sorted(set(missing) - set(unscorable))
        recent_retry_missing = sorted(set(recent_missing) - set(unscorable))
        ab_eligible = complete >= AB_RECENT_DAYS and not recent_missing
        status = (
            "READY" if complete >= len(expected) and len(expected) >= MIN_TREND_DAYS
            else "TREND_READY" if ab_eligible
            else "PENDING"
        )
        output.append({
            "code": code,
            "name": str(stock.get("name") or code),
            "required_days": len(expected),
            "complete_days": complete,
            "first_score_date": min(present) if present else None,
            "last_score_date": max(present) if present else None,
            "missing_dates": missing,
            "recent_required_dates": recent_required,
            "recent_missing_dates": recent_missing,
            "unscorable_dates": unscorable,
            "retry_missing_dates": retry_missing,
            "recent_retry_missing_dates": recent_retry_missing,
            "ab_eligible": ab_eligible,
            "eligibility_status": status,
        })
    return output


def persist_coverage(
    rows: Sequence[Mapping], *, scope: str = "locked", error: str | None = None
) -> None:
    ensure_schema()
    with connection() as conn, conn.cursor() as cur:
        for row in rows:
            cur.execute(
                """INSERT INTO v52_history_coverage(
                     code,stock_name,pool_scope,required_days,complete_days,
                     first_score_date,last_score_date,missing_dates,
                     recent_required_dates,recent_missing_dates,ab_eligible,
                     unscorable_dates,
                     eligibility_status,last_attempt_at,last_error,updated_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s::jsonb,%s,now(),%s,now())
                   ON CONFLICT(code) DO UPDATE SET
                     stock_name=EXCLUDED.stock_name,
                     pool_scope=EXCLUDED.pool_scope,
                     required_days=EXCLUDED.required_days,
                     complete_days=EXCLUDED.complete_days,
                     first_score_date=EXCLUDED.first_score_date,
                     last_score_date=EXCLUDED.last_score_date,
                     missing_dates=EXCLUDED.missing_dates,
                     recent_required_dates=EXCLUDED.recent_required_dates,
                     recent_missing_dates=EXCLUDED.recent_missing_dates,
                     ab_eligible=EXCLUDED.ab_eligible,
                     unscorable_dates=EXCLUDED.unscorable_dates,
                     eligibility_status=EXCLUDED.eligibility_status,
                     last_attempt_at=EXCLUDED.last_attempt_at,
                     last_error=EXCLUDED.last_error,updated_at=now()""",
                (
                    row["code"], row["name"], scope, row["required_days"],
                    row["complete_days"], row["first_score_date"],
                    row["last_score_date"], json.dumps(row["missing_dates"]),
                    json.dumps(row["recent_required_dates"]),
                    json.dumps(row["recent_missing_dates"]),
                    bool(row["ab_eligible"]), json.dumps(row["unscorable_dates"]),
                    row["eligibility_status"], error,
                ),
            )


def refresh_status(
    days: int = DEFAULT_HISTORY_DAYS, *, scope: str = "locked"
) -> list[dict]:
    dates = target_dates(days)
    stocks = scope_stocks(scope)
    codes = [row["code"] for row in stocks]
    coverage = build_coverage(
        stocks, dates, score_dates(codes, dates),
        engine_excluded_dates(codes, dates, scope=scope),
    )
    persist_coverage(coverage, scope=scope)
    return coverage


def plan_backfill_dates(
    coverage: Sequence[Mapping], limit: int, minimum_days: int | None = None
) -> list[str]:
    """Prioritise dates missing from the least-covered stocks.

    A handful of irrecoverable legacy gaps must not starve a newly-added stock
    that still needs most of its history reconstructed.
    """
    weights: dict[str, int] = {}
    for row in coverage:
        target = min(
            int(row["required_days"]),
            int(minimum_days) if minimum_days is not None else int(row["required_days"]),
        )
        recent_missing = list(row.get("recent_retry_missing_dates", row.get("recent_missing_dates")) or [])
        retry_missing = list(row.get("retry_missing_dates", row.get("missing_dates")) or [])
        if int(row["complete_days"]) >= target and not recent_missing:
            continue
        deficit = max(1, target - int(row["complete_days"]))
        for missing_date in retry_missing:
            weights[missing_date] = weights.get(missing_date, 0) + deficit
        # AB needs the latest three consecutive score sessions. Give those
        # dates absolute priority even when the stock already has 15 older
        # observations.
        for missing_date in recent_missing:
            weights[missing_date] = weights.get(missing_date, 0) + 100_000
    ranked = sorted(weights, key=lambda day: (-weights[day], -int(day.replace("-", ""))))
    return ranked[:max(1, int(limit))]


def _backfill_window_open(now: datetime) -> bool:
    if now.weekday() >= 5:
        return True
    current = now.time()
    return current < dt_time(8, 45) or current >= dt_time(15, 10)


def run_once(
    *, days: int = DEFAULT_HISTORY_DAYS, batch_dates: int = 2,
    minimum_days: int = DEFAULT_USABLE_DAYS,
    scope: str = "locked", force: bool = False, dry_run: bool = False,
) -> dict:
    verify_locked_engine()
    before = refresh_status(days, scope=scope)
    missing = sorted({day for row in before for day in row["missing_dates"]}, reverse=True)
    result = {
        "checked_at": datetime.now().astimezone().isoformat(),
        "scope": scope,
        "locked_count": len(before),
        "trend_ready_count": sum(
            bool(row["ab_eligible"]) for row in before
        ),
        "fully_ready_count": sum(row["eligibility_status"] == "READY" for row in before),
        "usable_ready_count": sum(
            row["complete_days"] >= min(minimum_days, row["required_days"])
            for row in before
        ),
        "minimum_usable_days": minimum_days,
        "missing_dates": missing,
        "selected_dates": [],
        "status": "ready" if not missing else "pending",
    }
    selected = plan_backfill_dates(before, batch_dates, minimum_days)
    if not selected:
        result["status"] = "usable_ready"
        return result
    if dry_run:
        result["selected_dates"] = selected
        return result
    if not force and not _backfill_window_open(datetime.now().astimezone()):
        result["status"] = "deferred_trading_hours"
        return result
    result["selected_dates"] = selected
    try:
        with producer_lock():
            reports = produce_historical(
                selected, workers=6, persist=True,
                locked_pool=(scope == "locked"),
                trend_reserve_pool=(scope == "reserve"),
            )
        after = refresh_status(days, scope=scope)
        result.update({
            "status": "backfilled",
            "reports": reports,
            "trend_ready_count": sum(
                bool(row["ab_eligible"]) for row in after
            ),
            "fully_ready_count": sum(
                row["eligibility_status"] == "READY" for row in after
            ),
        })
    except Exception as exc:
        persist_coverage(
            before, scope=scope, error=f"{type(exc).__name__}: {exc}"[:1000]
        )
        result.update({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=DEFAULT_HISTORY_DAYS)
    parser.add_argument("--batch-dates", type=int, default=2)
    parser.add_argument("--minimum-days", type=int, default=DEFAULT_USABLE_DAYS)
    parser.add_argument("--scope", choices=("locked", "mqtt", "reserve"), default="locked")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = run_once(
        days=args.days, batch_dates=args.batch_dates,
        minimum_days=args.minimum_days, scope=args.scope,
        force=args.force, dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 1 if result["status"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
