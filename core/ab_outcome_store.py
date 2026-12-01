# -*- coding: utf-8 -*-
"""Immutable AB captures and market-price observations, never account returns.

The publication hook takes the publisher's cursor so ledger failure rolls back
the publication as well. Installation is explicit; status never installs tables.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo

from core.l2_pg import connection

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "sql" / "create_ab_outcome_ledger_pg.sql"
ZONE = ZoneInfo("Asia/Shanghai")
HORIZONS = (1, 3, 5, 7)
LEDGER_VERSION = "ab_candidate_observation_v1"
RETURN_KIND = "ADJUSTED_MARKET_PRICE_OBSERVATION_NOT_ACCOUNT_RETURN"


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)


def _hash(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _day(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).replace("-", "")[:8], "%Y%m%d").date()


def _aware(value) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("publication timestamp must have an explicit timezone")
    return parsed.astimezone(ZONE)


def strategy_manifest() -> dict:
    """Hash current code as provenance; no scoring code is imported or executed."""
    paths = ("core/channel_b_scanner.py", "tmp_screening_v5.2.py")
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in paths}


def install_schema() -> dict:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA.read_text(encoding="utf-8"))
    return status_report()


def record_publication(cur, signal_date, candidates: Sequence[Mapping], *, universe_count: int,
                       detail: Mapping | None = None, capture_mode="LIVE_PUBLICATION",
                       published_at=None, manifest: Mapping | None = None) -> dict:
    """Append a content-addressed capture in the caller's existing transaction."""
    if cur.connection.autocommit:
        raise RuntimeError("AB outcome capture requires the publisher transaction")
    if capture_mode not in ("LIVE_PUBLICATION", "HISTORICAL_RECOVERY"):
        raise ValueError("invalid capture mode")
    cur.execute("SELECT activated_at,benchmark_code FROM ab_outcome_loop_state WHERE singleton=1")
    state = cur.fetchone()
    if not state:
        raise RuntimeError("AB outcome ledger is not installed/activated")
    activation, benchmark = state
    cur.execute("SELECT clock_timestamp()")
    captured = _aware(cur.fetchone()[0])
    published = _aware(published_at) if published_at is not None else captured
    if published > captured + timedelta(seconds=5):
        raise ValueError("publication timestamp cannot be in the future")
    signal_day = _day(signal_date)
    cohort = "PROSPECTIVE" if (
        capture_mode == "LIVE_PUBLICATION" and published >= _aware(activation)
    ) else "HISTORICAL_RECOVERY"
    codes = [str(item["code"]) for item in candidates]
    if len(codes) != len(set(codes)):
        raise ValueError("duplicate candidate code in publication")
    manifest = dict(manifest) if manifest is not None else (
        strategy_manifest() if capture_mode == "LIVE_PUBLICATION"
        else {"historical_strategy_version": "UNKNOWN_AT_ORIGINAL_PUBLICATION"}
    )
    version = _hash(manifest)
    # Stable ranking mirrors load_candidates; capture never changes publisher data.
    ordered = sorted((dict(item) for item in candidates), key=lambda item: (-float(item["ranking_score"]), str(item["code"])))
    payload = {"signal_date": str(signal_day), "universe_count": int(universe_count),
               "detail": dict(detail or {}), "candidates": ordered, "strategy_version": version,
               "capture_mode": capture_mode}
    digest = _hash(payload)
    batch_id = "abb_" + digest
    cur.execute(
        """INSERT INTO ab_outcome_batches
           (batch_id,signal_date,cohort,capture_mode,published_at,strategy_version,strategy_manifest,
            payload_sha256,universe_count,candidate_count,publication_detail,candidate_payload)
           VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb,%s::jsonb)
           ON CONFLICT(batch_id) DO NOTHING RETURNING batch_id""",
        (batch_id, signal_day, cohort, capture_mode, published, version, _json(manifest), digest,
         int(universe_count), len(ordered), _json(detail or {}), _json(ordered)),
    )
    inserted = cur.fetchone() is not None
    if inserted:
        for rank, item in enumerate(ordered, 1):
            observation_id = "abo_" + _hash([batch_id, str(item["code"])])
            cur.execute(
                """INSERT INTO ab_outcome_candidates(observation_id,batch_id,code,name,candidate_rank,evidence)
                   VALUES(%s,%s,%s,%s,%s,%s::jsonb)""",
                (observation_id, batch_id, str(item["code"]), item.get("name") or "", rank, _json(item)),
            )
            for horizon in HORIZONS:
                cur.execute(
                    """INSERT INTO ab_candidate_outcomes(observation_id,horizon,benchmark_code)
                       VALUES(%s,%s,%s)""", (observation_id, horizon, benchmark),
                )
    return {"batch_id": batch_id, "inserted": inserted,
            "candidate_count": len(ordered) if inserted else 0, "cohort": cohort}


def sync_historical() -> dict:
    """Recover existing rows with their timestamps; never invent prior versions."""
    from psycopg2.extras import RealDictCursor
    stats = {"runs_examined": 0, "batches_inserted": 0, "candidates_inserted": 0,
             "cohort": "HISTORICAL_RECOVERY", "prior_overwritten_versions_recoverable": False}
    with connection() as conn:
        conn.autocommit = False
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as read_cur, conn.cursor() as write_cur:
                read_cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                read_cur.execute("SELECT * FROM ab_candidate_runs WHERE status='COMPLETE' ORDER BY signal_date")
                runs = [dict(row) for row in read_cur.fetchall()]
                for run in runs:
                    read_cur.execute("SELECT evidence FROM ab_daily_candidates WHERE signal_date=%s ORDER BY ranking_score DESC,code", (run["signal_date"],))
                    candidates = [row["evidence"] for row in read_cur.fetchall()]
                    if len(candidates) != run["candidate_count"]:
                        raise RuntimeError(f"historical run count mismatch: {run['signal_date']}")
                    result = record_publication(write_cur, run["signal_date"], candidates,
                                                universe_count=run["universe_count"], detail=run["detail"],
                                                capture_mode="HISTORICAL_RECOVERY", published_at=run["completed_at"])
                    stats["runs_examined"] += 1
                    stats["batches_inserted"] += int(result["inserted"])
                    stats["candidates_inserted"] += result["candidate_count"]
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True
    return stats


def _records(frame) -> list[dict]:
    return [] if frame is None else (frame.to_dict("records") if hasattr(frame, "to_dict") else [dict(row) for row in frame])


def _index(frame, date_key="trade_date") -> dict[date, dict]:
    indexed = {}
    for row in _records(frame):
        day = _day(row[date_key])
        if day in indexed:
            raise ValueError(f"duplicate input date: {day}")
        indexed[day] = row
    return indexed


def _positive(value) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("price/factor/volume must be finite and positive")
    return number


def evaluate_observation(signal: Mapping, *, calendar, daily, adjustments, benchmark,
                         as_of: datetime) -> dict:
    """Compute same-window adjusted price returns, explicitly not executions.

    Every exchange session through the target must have a stock bar and factor.
    A suspension/missing row blocks evaluation; it cannot slide the horizon.
    """
    now = _aware(as_of)
    result = {"status": "PENDING", "reason": "AWAITING_OBSERVATION_WINDOW", "metrics": {},
              "provenance": {"calculation_version": LEDGER_VERSION, "return_kind": RETURN_KIND,
                             "observed_at": now.isoformat()}, "forward_sample_eligible": False,
              "publication_timing": None, "first_entry_date": None, "target_date": None}
    try:
        signal_day = _day(signal["signal_date"])
        horizon = int(signal["horizon"])
        if horizon not in HORIZONS:
            raise ValueError("unsupported horizon")
        cal = _index(calendar, "cal_date")
        # An incomplete calendar must not silently shift T+N across a missing day.
        check_until = min(now.date(), signal_day + timedelta(days=35))
        needed_days = [signal_day + timedelta(days=n) for n in range((check_until-signal_day).days+1)]
        if not needed_days or any(day not in cal for day in needed_days):
            raise ValueError("TRADING_CALENDAR_INCOMPLETE")
        if int(cal[signal_day]["is_open"]) != 1:
            raise ValueError("SIGNAL_DATE_NOT_OPEN")
        sessions = sorted(day for day, row in cal.items() if day > signal_day and int(row["is_open"]) == 1)
        if len(sessions) < horizon:
            if now.date() > signal_day + timedelta(days=35):
                raise ValueError("INSUFFICIENT_EXCHANGE_SESSIONS_IN_35_DAY_WINDOW")
            return result
        first_day, target = sessions[0], sessions[horizon-1]
        result.update(first_entry_date=str(first_day), target_date=str(target))
        published = _aware(signal["published_at"])
        if published < datetime.combine(signal_day, time(15), ZONE):
            raise ValueError("PUBLICATION_PRECEDES_SIGNAL_CLOSE")
        before_open = published < datetime.combine(first_day, time(9, 30), ZONE)
        result["publication_timing"] = (
            "HISTORICAL_RECOVERY" if signal["cohort"] != "PROSPECTIVE"
            else "BEFORE_NEXT_OPEN" if before_open else "LATE_PUBLICATION"
        )
        result["forward_sample_eligible"] = signal["cohort"] == "PROSPECTIVE" and before_open
        result["provenance"].update({"calendar": [cal[day] for day in sorted(cal) if signal_day <= day <= target],
                                     "published_at": published.isoformat(),
                                     "entry_observation_boundary": datetime.combine(first_day, time(9, 30), ZONE).isoformat()})
        if now < datetime.combine(target, time(16), ZONE):
            return result
        path_days = [signal_day, *sessions[:horizon]]
        bars, factors, bench = _index(daily), _index(adjustments), _index(benchmark)
        for day in path_days:
            if day not in bars:
                raise ValueError(f"MISSING_OR_SUSPENDED_STOCK_BAR:{day}")
            if day not in factors:
                raise ValueError(f"ADJUSTMENT_FACTOR_UNVERIFIED:{day}")
            if day not in bench:
                raise ValueError(f"BENCHMARK_WINDOW_INCOMPLETE:{day}")
            for field in ("open", "close", "high", "low", "vol", "amount"):
                _positive(bars[day].get(field))
            if not (float(bars[day]["low"]) <= min(float(bars[day]["open"]), float(bars[day]["close"]))
                    <= max(float(bars[day]["open"]), float(bars[day]["close"])) <= float(bars[day]["high"])):
                raise ValueError(f"INCONSISTENT_OHLC:{day}")
            _positive(factors[day].get("adj_factor"))
            _positive(bench[day].get("open")); _positive(bench[day].get("close"))
        for previous, current in zip(path_days, path_days[1:]):
            if not math.isclose(float(factors[previous]["adj_factor"]), float(factors[current]["adj_factor"]), rel_tol=1e-10):
                expected_preclose = float(bars[previous]["close"]) * float(factors[previous]["adj_factor"]) / float(factors[current]["adj_factor"])
                reported_preclose = _positive(bars[current].get("pre_close"))
                if abs(reported_preclose / expected_preclose - 1) > 0.02:
                    raise ValueError(f"CORPORATE_ACTION_UNVERIFIED:{current}")
        adj = lambda day, field: float(bars[day][field]) * float(factors[day]["adj_factor"])
        pct = lambda finish, begin: (finish / begin - 1) * 100
        close_return = pct(adj(target, "close"), adj(signal_day, "close"))
        open_return = pct(adj(target, "close"), adj(first_day, "open"))
        benchmark_close = pct(float(bench[target]["close"]), float(bench[signal_day]["close"]))
        benchmark_open = pct(float(bench[target]["close"]), float(bench[first_day]["open"]))
        result["metrics"] = {
            "return_kind": RETURN_KIND,
            "signal_close_to_target_close_observation_pct": close_return,
            "next_open_to_target_close_observation_pct": open_return,
            "benchmark_signal_close_to_target_close_pct": benchmark_close,
            "benchmark_next_open_to_target_close_pct": benchmark_open,
            "excess_signal_close_observation_pct": close_return - benchmark_close,
            "excess_next_open_observation_pct": open_return - benchmark_open,
            "next_open_path_mfe_pct": pct(max(adj(day, "high") for day in path_days[1:]), adj(first_day, "open")),
            "next_open_path_mae_pct": pct(min(adj(day, "low") for day in path_days[1:]), adj(first_day, "open")),
            "costs_included": False, "tradability_or_fill_verified": False,
            "adjustment_method": "raw_price_times_daily_adj_factor_ratio",
        }
        result["provenance"].update({"stock_daily": [bars[day] for day in path_days],
                                    "adjustment_factors": [factors[day] for day in path_days],
                                    "benchmark_daily": [bench[day] for day in path_days],
                                    "benchmark_code": signal["benchmark_code"]})
        result["provenance"]["input_sha256"] = _hash(result["provenance"])
        result.update(status="COMPLETE", reason="OBSERVATION_COMPLETE_NOT_ACCOUNT_RETURN")
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        result.update(status="BLOCKED", reason=str(exc)[:1000], metrics={}, forward_sample_eligible=False)
    return result


def _ts_code(code: str) -> str:
    if "." in code:
        return code
    if code.startswith("6"):
        return code + ".SH"
    if code.startswith(("4", "8", "92")):
        return code + ".BJ"
    return code + ".SZ"


def backfill(*, limit=500, as_of: datetime | None = None, proxy=None) -> dict:
    from psycopg2.extras import RealDictCursor
    if int(limit) <= 0:
        raise ValueError("limit must be positive")
    now = _aware(as_of or datetime.now(ZONE))
    report = {"as_of": now.isoformat(), "return_kind": RETURN_KIND, "examined": 0,
              "completed": 0, "pending": 0, "blocked": 0, "failed": 0, "reasons": {}}
    with connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""SELECT o.*,c.code,b.signal_date,b.published_at,b.cohort
                           FROM ab_candidate_outcomes o JOIN ab_outcome_candidates c USING(observation_id)
                           JOIN ab_outcome_batches b USING(batch_id)
                           WHERE o.status <> 'COMPLETE'
                           ORDER BY b.signal_date,c.code,o.horizon LIMIT %s""", (int(limit),))
            rows = [dict(row) for row in cur.fetchall()]
            if not rows:
                cur.execute("SELECT count(*) AS batches FROM ab_outcome_batches")
                report["status"] = "NO_OP" if cur.fetchone()["batches"] else "NO_INPUT"
                return report
    if proxy is None:
        from core.tushare_proxy import get_proxy
        proxy = get_proxy()
    # Request-scoped deduplication only. No stale market cache is read or written.
    requests = {}
    common_inputs = {}
    for row in rows:
        report["examined"] += 1
        start = _day(row["signal_date"])
        end = min(now.date(), start + timedelta(days=35))
        query = {"start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d")}
        key = (row["code"], str(start), str(end), row["benchmark_code"])
        try:
            if key not in requests:
                try:
                    calendar_key = ("trade_cal", str(start), str(end))
                    benchmark_key = ("index_daily", row["benchmark_code"], str(start), str(end))
                    if calendar_key not in common_inputs:
                        common_inputs[calendar_key] = proxy.trade_cal(exchange="SSE", **query)
                    if benchmark_key not in common_inputs:
                        common_inputs[benchmark_key] = proxy.index_daily(ts_code=row["benchmark_code"], **query)
                    requests[key] = {
                        "calendar": common_inputs[calendar_key],
                        "daily": proxy.daily(ts_code=_ts_code(row["code"]), limit=0, **query),
                        "adjustments": proxy.adj_factor(ts_code=_ts_code(row["code"]), **query),
                        "benchmark": common_inputs[benchmark_key],
                    }
                except Exception as exc:
                    requests[key] = exc
            if isinstance(requests[key], Exception):
                raise requests[key]
            result = evaluate_observation(row, as_of=now, **requests[key])
            result["provenance"]["source"] = "official_core.tushare_proxy"
            result["provenance"]["query"] = {**query, "stock_ts_code": _ts_code(row["code"]), "benchmark_code": row["benchmark_code"]}
        except Exception as exc:
            report["failed"] += 1
            result = {"status": "BLOCKED", "reason": f"INPUT_FETCH_FAILED:{type(exc).__name__}:{exc}"[:1000],
                      "metrics": {}, "provenance": {"observed_at": now.isoformat(), "query": query,
                                                    "source": "official_core.tushare_proxy"},
                      "forward_sample_eligible": False, "publication_timing": None,
                      "first_entry_date": None, "target_date": None}
        report[{"COMPLETE": "completed", "PENDING": "pending", "BLOCKED": "blocked"}[result["status"]]] += 1
        report["reasons"][result["reason"]] = report["reasons"].get(result["reason"], 0) + 1
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE ab_candidate_outcomes SET status=%s,reason=%s,first_entry_date=%s,target_date=%s,
                               publication_timing=%s,forward_sample_eligible=%s,metrics=%s::jsonb,provenance=%s::jsonb,
                               checked_at=%s,completed_at=CASE WHEN %s='COMPLETE' THEN %s ELSE NULL END
                               WHERE observation_id=%s AND horizon=%s AND status <> 'COMPLETE'""",
                            (result["status"], result["reason"], result["first_entry_date"], result["target_date"],
                             result["publication_timing"], result["forward_sample_eligible"], _json(result["metrics"]),
                             _json(result["provenance"]), now, result["status"], now, row["observation_id"], row["horizon"]))
    report["status"] = "BLOCKED" if report["blocked"] else "OK"
    return report


def status_report() -> dict:
    """SELECT-only status; a missing schema is reported, never created."""
    from psycopg2.extras import RealDictCursor
    with connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT to_regclass('ab_outcome_loop_state') AS name")
            if cur.fetchone()["name"] is None:
                return {"installed": False, "status": "NOT_INSTALLED", "return_kind": RETURN_KIND}
            cur.execute("SELECT * FROM ab_outcome_loop_state WHERE singleton=1")
            activation = dict(cur.fetchone())
            cur.execute("SELECT cohort,count(*) AS batches,sum(candidate_count) AS captured_candidates,count(*) FILTER(WHERE candidate_count=0) AS zero_candidate_batches FROM ab_outcome_batches GROUP BY cohort ORDER BY cohort")
            batches = [dict(row) for row in cur.fetchall()]
            cur.execute("""SELECT b.cohort,o.horizon,o.status,count(*) AS observations,
                           count(*) FILTER(WHERE publication_timing='LATE_PUBLICATION') AS late_publications
                           FROM ab_candidate_outcomes o JOIN ab_outcome_candidates c USING(observation_id)
                           JOIN ab_outcome_batches b USING(batch_id) GROUP BY b.cohort,o.horizon,o.status ORDER BY b.cohort,o.horizon,o.status""")
            outcomes = [dict(row) for row in cur.fetchall()]
            cur.execute("""SELECT count(DISTINCT (b.signal_date,c.code)) AS candidate_dates,
                           count(DISTINCT (b.signal_date,c.code)) FILTER(WHERE b.cohort='PROSPECTIVE') AS prospective_candidate_dates,
                           count(DISTINCT (b.signal_date,c.code)) FILTER(WHERE b.cohort='PROSPECTIVE' AND o.horizon=7 AND o.status='COMPLETE' AND o.forward_sample_eligible) AS mature_forward_7d_samples
                           FROM ab_outcome_candidates c JOIN ab_outcome_batches b USING(batch_id)
                           LEFT JOIN ab_candidate_outcomes o USING(observation_id)""")
            counts = dict(cur.fetchone())
            cur.execute("SELECT reason,count(*) AS observations FROM ab_candidate_outcomes WHERE status='BLOCKED' GROUP BY reason ORDER BY count(*) DESC")
            blocked = [dict(row) for row in cur.fetchall()]
    return {"installed": True, "ledger_version": LEDGER_VERSION, "activation": activation,
            "return_kind": RETURN_KIND, "batches": batches, "outcomes": outcomes,
            "independent_samples": counts, "blocked_reasons": blocked,
            "actual_account_returns_proven": False, "production_rule_changes": False}
