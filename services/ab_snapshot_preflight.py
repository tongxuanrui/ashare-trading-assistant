"""Restore the latest completed AB input snapshot without running a strategy.

Only the latest closed trading day may be repaired. A rebuilt snapshot uses the
current PostgreSQL locked pool; its membership evidence is reported explicitly
and must never be represented as historical point-in-time membership.
"""
from __future__ import annotations

import argparse
from datetime import datetime, time as daytime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SHANGHAI = timezone(timedelta(hours=8))
DEFAULT_TIMEOUT = 600


def _clock(now=None):
    value = now or datetime.now(SHANGHAI)
    if value.tzinfo is None:
        raise ValueError("now must include a timezone")
    return value.astimezone(SHANGHAI)


def select_target(now=None, proxy=None) -> tuple[str, dict]:
    """Choose the last explicit open day, never infer days from weekdays."""
    from core.tushare_proxy import get_proxy, _calendar_rows, _CALENDAR_SOURCE

    current = _clock(now)
    end = current.date() - timedelta(days=1) if current.time() < daytime(16) else current.date()
    start = end - timedelta(days=60)
    frame = (proxy or get_proxy()).trade_cal(
        exchange="SSE", start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
        fields="exchange,cal_date,is_open,pretrade_date",
    )
    _calendar_rows(frame, "SSE", start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    if (frame.attrs.get("source") != _CALENDAR_SOURCE
            or frame.attrs.get("transport") not in ("live", "verified_calendar_cache")
            or frame.attrs.get("coverage_complete") is not True):
        raise ValueError("calendar provenance is not verified")
    dates = sorted(frame.loc[frame.is_open == 1, "cal_date"].astype(str).tolist())
    if not dates:
        raise ValueError("calendar has no verified open date")
    return dates[-1], {"requested_start": start.strftime("%Y%m%d"),
                       "requested_end": end.strftime("%Y%m%d"),
                       "close_cutoff_local": "16:00 Asia/Shanghai",
                       "provenance": dict(frame.attrs)}


def load_pool_evidence() -> dict:
    from services.v52_daily_snapshot import load_locked_pool

    universe, _ = load_locked_pool()
    ordered = [str(code).split(".")[0] for code in universe.codes]
    if not ordered or len(set(ordered)) != len(ordered):
        raise ValueError("current locked pool empty or duplicated")
    return {
        "source": "PostgreSQL.pool_locked_codes WHERE enabled ORDER BY priority,code",
        "observed_at": _clock().isoformat(),
        "membership_basis": "current_pool_observed_at_preflight",
        "historical_membership_proven": False,
        "pool_version": universe.version,
        "ordered_codes_sha256": hashlib.sha256(",".join(ordered).encode("ascii")).hexdigest(),
        "expected_count": len(ordered), "ordered_codes": ordered,
    }


def validate_archive(target: str, pool: dict) -> dict:
    from core.channel_b_scanner import snapshot_path_for_date, load_v52_snapshot
    from services.v52_daily_snapshot import ENGINE_SHA256, verify_locked_engine

    path = snapshot_path_for_date(target, locked_pool=True)
    expected_name = f"v52_locked_{target}_close.json"
    if path.name != expected_name or not path.is_file():
        return {"valid": False, "reason": "DATE_SPECIFIC_LOCKED_ARCHIVE_MISSING", "path": str(path)}
    try:
        verify_locked_engine()
        payload = load_v52_snapshot(path, expected_trade_date=target)
        quality = payload.get("quality") or {}
        expected = set(pool["ordered_codes"])
        count = len(expected)
        iso = datetime.strptime(target, "%Y%m%d").date().isoformat()
        if payload.get("pool_version") != f"{pool['pool_version']}:{iso}":
            raise ValueError("POOL_VERSION_MISMATCH")
        if quality.get("core_modified") is not False or quality.get("engine_sha256") != ENGINE_SHA256:
            raise ValueError("ENGINE_PROVENANCE_MISMATCH")
        if (quality.get("expected_count") != count
                or quality.get("complete_input_count") != count
                or quality.get("complete_count") != count
                or quality.get("failed_input_codes")):
            raise ValueError("INCOMPLETE_POOL_INPUTS")
        evidence = quality.get("per_code") or {}
        if set(evidence) != expected or any(item.get("passed") is not True for item in evidence.values()):
            raise ValueError("POOL_CODE_EVIDENCE_MISMATCH")
        results = payload.get("results") or []
        codes = [str(item.get("code", "")).split(".")[0] for item in results]
        if (len(set(codes)) != len(codes) or not set(codes).issubset(expected)
                or quality.get("result_count") != len(results)
                or set(quality.get("result_codes") or []) != set(codes)
                or any(item.get("l2_date") != iso for item in results)):
            raise ValueError("RESULT_DATE_OR_CODE_MISMATCH")
        return {"valid": True, "reason": "VERIFIED", "path": str(path),
                "target_trade_date": target, "expected_count": count,
                "complete_input_count": count, "result_count": len(results),
                "engine_excluded_codes": sorted(expected - set(codes)),
                "completed_at": payload.get("completed_at"),
                "engine_sha256": ENGINE_SHA256, "pool_version": payload["pool_version"]}
    except Exception as exc:
        # No raw exception text or traceback enters the scheduler report.
        reasons = {"POOL_VERSION_MISMATCH", "ENGINE_PROVENANCE_MISMATCH", "INCOMPLETE_POOL_INPUTS",
                   "POOL_CODE_EVIDENCE_MISMATCH", "RESULT_DATE_OR_CODE_MISMATCH"}
        reason = str(exc) if str(exc) in reasons else "ARCHIVE_VALIDATION_FAILED"
        return {"valid": False, "reason": reason, "path": str(path),
                "error_type": type(exc).__name__}


def check_ch_ready(target: str, codes: list[str]) -> dict:
    """A small official query precedes any larger producer run.

    This probe only proves sampled data availability; the archive's full-pool
    input check remains authoritative after the producer finishes.
    """
    from core.ch_query_gateway import fetch_transaction_flow, QueryPolicy

    selected = codes[:1]
    iso = datetime.strptime(target, "%Y%m%d").date().isoformat()
    rows = fetch_transaction_flow(selected, [target], policy=QueryPolicy(
        batch_size=1, max_execution_time=15, retries=0,
    ))
    row = rows.get(selected[0], {}).get(iso, {})
    latest = row.get("latest_at")
    ready = bool(row.get("total", 0) > 0 and latest is not None
                 and latest.date().isoformat() == iso and latest.time() >= daytime(14, 57))
    return {"ready": ready, "source": "core.ch_query_gateway.fetch_transaction_flow",
            "sample_codes": selected, "trade_date": target,
            "sample_transactions": row.get("total", 0), "latest_at": str(latest) if latest else None,
            "full_pool_readiness_proven": False}


def _terminate_tree(process) -> dict:
    """Kill only this known child and its descendants; verify cleanup."""
    import psutil

    try:
        root = psutil.Process(process.pid)
        members = root.children(recursive=True) + [root]
    except psutil.NoSuchProcess:
        members = []
    except psutil.AccessDenied:
        members = [psutil.Process(process.pid)]
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for member in members:
        try:
            member.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    try:
        process.kill()
    except OSError:
        pass
    _, alive = psutil.wait_procs(members, timeout=10)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        return {"status": "FAILED", "remaining_processes": max(1, len(alive))}
    return {"status": "TERMINATED" if not alive else "FAILED", "remaining_processes": len(alive)}


def _run_bounded(command: list[str], timeout: int) -> dict:
    """Suppress producer output (which can include provider exception details)."""
    options = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)
               | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)} if os.name == "nt" else {"start_new_session": True}
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=output, **options)
        try:
            code = process.wait(timeout=timeout)
            return {"status": "COMPLETED" if code == 0 else "FAILED", "exit_code": code}
        except subprocess.TimeoutExpired:
            return {"status": "TIMEOUT", "exit_code": 124, "cleanup": _terminate_tree(process)}


def run_preflight(*, timeout=DEFAULT_TIMEOUT, now=None) -> dict:
    """READY/ BLOCKED report for the accounting scheduler; never send or trade."""
    report = {"status": "BLOCKED", "checked_at": _clock(now).isoformat(),
              "strategy_changed": False, "orders_submitted": 0, "notifications_sent": 0}
    if not 1 <= int(timeout) <= 1800:
        return dict(report, reason="INVALID_TIMEOUT")
    try:
        target, calendar = select_target(now)
        report.update(target_trade_date=target, calendar=calendar)
        pool = load_pool_evidence()
        report["pool"] = pool
        archive = validate_archive(target, pool)
        report["archive_before"] = archive
        if archive["valid"]:
            return dict(report, status="READY", action="REUSED_VERIFIED_ARCHIVE", archive=archive)
        try:
            report["ch_probe"] = check_ch_ready(target, pool["ordered_codes"])
        except Exception as exc:
            return dict(report, reason="CH_NOT_READY", error_type=type(exc).__name__)
        if not report["ch_probe"]["ready"]:
            return dict(report, reason="CH_NOT_READY")
        command = [sys.executable, "-B", "-m", "services.v52_daily_snapshot",
                   "--backfill", target, "--locked-pool", "--workers", "3"]
        report["producer"] = _run_bounded(command, int(timeout))
        if report["producer"]["exit_code"] != 0:
            return dict(report, reason="PRODUCER_" + report["producer"]["status"])
        pool_after = load_pool_evidence()
        if pool_after["ordered_codes_sha256"] != pool["ordered_codes_sha256"]:
            return dict(report, reason="POOL_CHANGED_DURING_REBUILD", pool_after=pool_after)
        archive = validate_archive(target, pool)
        report["archive"] = archive
        if not archive["valid"]:
            return dict(report, reason="REBUILT_ARCHIVE_INVALID")
        return dict(report, status="READY", action="REBUILT_LATEST_CLOSED_DAY")
    except Exception as exc:
        return dict(report, reason="PREFLIGHT_INPUT_UNAVAILABLE", error_type=type(exc).__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    args = parser.parse_args()
    report = run_preflight(timeout=args.timeout)
    print(json.dumps(report, ensure_ascii=False, default=str))
    return 0 if report["status"] == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
