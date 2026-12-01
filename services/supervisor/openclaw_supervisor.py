"""OpenClaw service supervisor.

The initial production profile is deliberately observe-only: it never starts,
stops, or restarts a process.  It evaluates the external-interface health that
Windows Service Control Manager cannot see and persists a machine-readable
snapshot for later takeover.
"""

from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, time as clock_time
from typing import Any, Dict, Iterable, Optional, Tuple


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config" / "supervisor.json"
LOCK_PATH = ROOT / "logs" / "openclaw_supervisor.lock"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class CheckResult:
    status: str
    reason: str
    observed_at: str
    details: Dict[str, Any]


def load_config(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        config = json.load(handle)
    if not config.get("observe_only", True):
        raise ValueError("This rollout only permits observe_only=true")
    return config


def setup_logging(log_path: Path, max_bytes: int, backup_count: int) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("openclaw.supervisor")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s pid=%(process)d %(levelname)s %(message)s")
    handler = RotatingFileHandler(
        log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    logger.addHandler(console)
    return logger


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(name, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        if os.path.exists(name):
            os.unlink(name)


def windows_service_state(name: str) -> Dict[str, Any]:
    completed = subprocess.run(
        ["sc.exe", "queryex", name], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=10, check=False,
        creationflags=CREATE_NO_WINDOW,
    )
    combined = (completed.stdout or "") + (completed.stderr or "")
    state = "UNKNOWN"
    pid = None
    for line in combined.splitlines():
        stripped = line.strip()
        if stripped.startswith("STATE") and ":" in stripped:
            state = stripped.split(":", 1)[1].strip().split()[-1]
        elif stripped.startswith("PID") and ":" in stripped:
            try:
                pid = int(stripped.split(":", 1)[1].strip())
            except ValueError:
                pid = None
    return {"name": name, "state": state, "pid": pid, "returncode": completed.returncode}


def _cim_process_identity(pid: int) -> Dict[str, Any]:
    script = (
        f"$p=Get-CimInstance Win32_Process -Filter \"ProcessId={pid}\"; "
        "if($p){$p|Select-Object ProcessId,ParentProcessId,Name|ConvertTo-Json -Compress}"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=10, check=False,
        creationflags=CREATE_NO_WINDOW,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return {}
    return json.loads(completed.stdout)


def process_identity(pid_file: Path, expected_fragment: str, expected_parent_pid: Optional[int] = None) -> Dict[str, Any]:
    result: Dict[str, Any] = {"pid_file": str(pid_file), "pid": None, "matches": False}
    try:
        pid = int(pid_file.read_text(encoding="utf-8-sig").strip())
        result["pid"] = pid
    except (OSError, ValueError) as exc:
        result["error"] = f"pid_file: {exc}"
        return result
    try:
        import psutil  # type: ignore

        process = psutil.Process(pid)
        command = " ".join(process.cmdline())
        result.update({
            "running": process.is_running(),
            "matches": expected_fragment.lower() in command.lower(),
            "command_fragment": expected_fragment,
        })
    except Exception as exc:  # protected service processes can deny cmdline access
        result["commandline_error"] = str(exc)
        try:
            cim = _cim_process_identity(pid)
            name = str(cim.get("Name", "")).lower()
            parent = cim.get("ParentProcessId")
            result.update({"running": bool(cim), "process_name": name, "parent_pid": parent})
            if bool(cim) and name in {"python.exe", "pythonw.exe"} and expected_parent_pid:
                result["matches"] = int(parent) == int(expected_parent_pid)
                result["identity_basis"] = "python child of Windows service wrapper"
        except Exception as fallback_exc:
            result["error"] = f"process fallback: {fallback_exc}"
    return result


def read_l2_database() -> Dict[str, Any]:
    """Read the production PostgreSQL path without touching legacy SQLite."""
    from core.l2_pg import fetchone
    from core.mqtt_config import get_subscription_snapshot

    result: Dict[str, Any] = {
        "backend": "postgresql",
        "subscriptions": len(get_subscription_snapshot().stocks),
    }
    connectivity = fetchone("SELECT current_database(), now()")
    result["connectivity"] = {
        "database": str(connectivity[0]),
        "server_time": connectivity[1].isoformat(),
    }
    return result


def read_health_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        stamp = payload.get("updated_at") or payload.get("heartbeat_at") or payload.get("completed_at")
        updated = datetime.fromisoformat(stamp)
        if updated.tzinfo:
            updated = updated.astimezone().replace(tzinfo=None)
        payload["snapshot_age_seconds"] = round((datetime.now() - updated).total_seconds(), 1)
        return payload
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_trade_day(day) -> bool:
    try:
        from core.trading_calendar import is_trade_day as calendar_check

        return bool(calendar_check(day))
    except Exception:
        return day.weekday() < 5


def trading_session_expected(now: datetime, grace_seconds: int = 120) -> bool:
    if not is_trade_day(now.date()):
        return False
    seconds = now.hour * 3600 + now.minute * 60 + now.second
    morning_start = 9 * 3600 + 30 * 60 + grace_seconds
    morning_end = 11 * 3600 + 30 * 60
    afternoon_start = 13 * 3600 + grace_seconds
    afternoon_end = 15 * 3600
    return morning_start <= seconds <= morning_end or afternoon_start <= seconds <= afternoon_end


def parse_market_timestamp(entry: Optional[Dict[str, Any]]) -> Optional[datetime]:
    if not entry or not entry.get("trade_date") or not entry.get("trade_time"):
        return None
    raw_time = str(entry["trade_time"]).strip()
    formats: Iterable[str] = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H%M%S%f", "%Y-%m-%d %H%M%S")
    value = f"{entry['trade_date']} {raw_time}"
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def evaluate_l2(config: Dict[str, Any], now: Optional[datetime] = None) -> CheckResult:
    now = now or datetime.now()
    observed_at = now.isoformat(timespec="seconds")
    service_name = config.get("legacy_service_name") or config.get("service_name")
    service = windows_service_state(service_name) if service_name else None
    identity = process_identity(
        Path(config["pid_file"]),
        config["expected_process_fragment"],
        service.get("pid") if service and service.get("state") == "RUNNING" else None,
    )
    details: Dict[str, Any] = {
        "process_owner": config.get("process_owner", "startup_singleton"),
        "legacy_service": service,
        "process_identity": identity,
    }
    if identity.get("running") is False or not identity.get("matches"):
        return CheckResult("DOWN", "L2 worker PID identity is invalid", observed_at, details)
    health_file = read_health_file(Path(config["health_path"]))
    details["service_health_file"] = health_file
    try:
        database = read_l2_database()
        details["database"] = database
    except Exception as exc:
        details["database_error"] = str(exc)
        return CheckResult("DEGRADED", "L2 database health query failed", observed_at, details)
    latest = None
    if health_file:
        raw_last_write = health_file.get("pg_writer", {}).get("last_write_at")
        if raw_last_write:
            try:
                latest = datetime.fromisoformat(str(raw_last_write))
                if latest.tzinfo:
                    latest = latest.astimezone().replace(tzinfo=None)
            except ValueError:
                latest = None
    details["latest_market_timestamp"] = latest.isoformat() if latest else None
    details["flow_expected_now"] = trading_session_expected(now, int(config["session_grace_seconds"]))
    if health_file is None:
        return CheckResult("DOWN", "L2 worker health file is missing or invalid", observed_at, details)
    health_age = float(health_file.get("snapshot_age_seconds", 999999))
    if health_age > int(config["health_file_stale_seconds"]):
        return CheckResult("DOWN", "L2 worker health file is stale", observed_at, details)
    if health_file.get("pg_writer", {}).get("backend") != "postgresql":
        return CheckResult("DOWN", "L2 writer backend is not PostgreSQL", observed_at, details)
    expected_stocks = int(config.get("expected_subscribed_stock_count", 100))
    details["expected_subscribed_stock_count"] = expected_stocks
    if int(health_file.get("desired_stock_count") or 0) != expected_stocks:
        return CheckResult(
            "DEGRADED",
            f"Desired L2 stock count is not {expected_stocks}",
            observed_at,
            details,
        )
    if int(health_file.get("subscribed_stock_count") or 0) != expected_stocks:
        return CheckResult(
            "DEGRADED",
            f"NATS subscribed stock count is not {expected_stocks}",
            observed_at,
            details,
        )
    if details["flow_expected_now"]:
        if health_file and health_file.get("snapshot_age_seconds", 999999) <= int(config["health_file_stale_seconds"]):
            if health_file.get("status") == "DOWN":
                return CheckResult("DOWN", "L2 worker reports external interface DOWN", observed_at, details)
            if health_file.get("status") == "DEGRADED":
                return CheckResult("DEGRADED", "L2 worker reports degraded data flow", observed_at, details)
        if latest is None:
            return CheckResult("DOWN", "No L2 market rows found during trading", observed_at, details)
        age = (now - latest).total_seconds()
        details["latest_age_seconds"] = round(age, 1)
        if age > int(config["down_after_seconds"]):
            return CheckResult("DOWN", "L2 data is stale during trading", observed_at, details)
        if age > int(config["degraded_after_seconds"]):
            return CheckResult("DEGRADED", "L2 data is delayed during trading", observed_at, details)
    if database.get("subscriptions") in (None, 0):
        return CheckResult("DEGRADED", "No active Level-2 subscriptions found", observed_at, details)
    if details["flow_expected_now"]:
        return CheckResult("HEALTHY_TRADING", "Service and realtime data path are healthy", observed_at, details)
    return CheckResult("HEALTHY_IDLE", "Service healthy; realtime market flow is not expected now", observed_at, details)


class TransitionNotifier:
    def __init__(self, config: Dict[str, Any], logger: logging.Logger):
        self.enabled = bool(config.get("notifications_enabled", False))
        self.logger = logger

    def send(self, old: Optional[str], result: CheckResult) -> bool:
        if not should_notify_transition(old, result.status):
            self.logger.info(
                "notification suppressed for equivalent health states: %s -> %s",
                old or "UNKNOWN",
                result.status,
            )
            return False
        if not self.enabled:
            self.logger.info("notification suppressed (shadow mode): %s -> %s", old, result.status)
            return False
        healthy = result.status.startswith("HEALTHY")
        title = "OpenClaw L2 recovered" if healthy else "OpenClaw L2 alert"
        try:
            from core.notification_gateway import enqueue_text

            ok = enqueue_text(
                f"{old or 'UNKNOWN'} -> {result.status}\n{result.reason}\n{result.observed_at}",
                title=title,
                source="supervisor",
                event_type="l2_health_transition",
                severity="info" if healthy else "critical",
                dedup_key=f"supervisor:l2:{result.status}",
            )
            self.logger.info("transition notification queued=%s", ok)
            return ok
        except Exception as exc:
            self.logger.error("transition notification enqueue failed: %s", exc)
            return False


def status_family(status: Optional[str]) -> str:
    """Collapse operational sub-states that have the same alert meaning."""
    value = str(status or "UNKNOWN").upper()
    if value.startswith("HEALTHY"):
        return "HEALTHY"
    return value


def should_notify_transition(old: Optional[str], new: str) -> bool:
    """Notify only when the alert family changes.

    HEALTHY_IDLE, HEALTHY_TRADING, and legacy HEALTHY are presentation
    sub-states.  Moving between them must never generate a recovery alert.
    """
    return status_family(old) != status_family(new)


def previous_status(state_path: Path) -> Optional[str]:
    try:
        return json.loads(state_path.read_text(encoding="utf-8-sig"))["l2"]["status"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read_supervisor_state(state_path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(state_path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def stabilize_l2(raw: CheckResult, previous: Dict[str, Any], config: Dict[str, Any]) -> Tuple[CheckResult, Dict[str, Any]]:
    """对瞬时NATS断连做持久化防抖，不掩盖持续故障。

    DOWN连续3次(默认90秒)、DEGRADED连续2次、恢复连续2次才改变对外状态。
    原始探测始终保存在raw_l2中，便于诊断。
    """
    old_l2 = previous.get("l2") if isinstance(previous.get("l2"), dict) else {}
    old_status = old_l2.get("status")
    if not old_status:
        return raw, {"candidate_status": None, "consecutive_checks": 0}
    if raw.status == old_status:
        return raw, {"candidate_status": None, "consecutive_checks": 0}
    if status_family(raw.status) == status_family(str(old_status)):
        return raw, {
            "candidate_status": None,
            "consecutive_checks": 0,
            "equivalent_health_transition": f"{old_status}->{raw.status}",
        }

    prior = previous.get("debounce") if isinstance(previous.get("debounce"), dict) else {}
    count = int(prior.get("consecutive_checks") or 0) + 1 if prior.get("candidate_status") == raw.status else 1
    threshold_key = "recovery_confirm_checks" if raw.status.startswith("HEALTHY") else (
        "down_confirm_checks" if raw.status == "DOWN" else "degraded_confirm_checks"
    )
    threshold = max(1, int(config.get(threshold_key, 2)))
    debounce = {"candidate_status": raw.status, "consecutive_checks": count,
                "required_checks": threshold, "raw_reason": raw.reason}
    if count >= threshold:
        return raw, {"candidate_status": None, "consecutive_checks": 0,
                     "confirmed_status": raw.status, "confirmed_after_checks": count}

    details = dict(old_l2.get("details") or {})
    details["pending_transition"] = debounce
    details["latest_raw_check"] = asdict(raw)
    held = CheckResult(
        str(old_status), str(old_l2.get("reason") or "Holding previous stable state"),
        raw.observed_at, details,
    )
    return held, debounce


def evaluate_business(config: Dict[str, Any], now: Optional[datetime] = None) -> CheckResult:
    """Evaluate business artifacts, canonical pool, disk safety, and engine locks."""
    now = now or datetime.now()
    observed_at = now.isoformat(timespec="seconds")
    details: Dict[str, Any] = {"components": {}, "jobs": {}}
    failures, warnings = [], []
    for component in config.get("health_components", []):
        payload = read_health_file(Path(component["path"]))
        details["components"][component["name"]] = payload
        if payload is None:
            failures.append(f"{component['name']}:missing_health")
            continue
        age = float(payload.get("snapshot_age_seconds") or 999999)
        if age > int(component.get("down_after_seconds", component.get("stale_seconds", 300) * 2)):
            failures.append(f"{component['name']}:stale={age:.0f}s")
        elif age > int(component.get("stale_seconds", 300)):
            warnings.append(f"{component['name']}:stale={age:.0f}s")
        status = str(payload.get("status") or "").lower()
        if status in {"failed", "error", "down"}:
            failures.append(f"{component['name']}:status={status}")
    for job in config.get("job_artifacts", []):
        payload = read_health_file(Path(job["path"]))
        details["jobs"][job["name"]] = payload
        if payload is None:
            warnings.append(f"{job['name']}:no_artifact")
            continue
        if payload.get("status") == "failed":
            failures.append(f"{job['name']}:failed")
        elif float(payload.get("snapshot_age_seconds") or 999999) > int(job.get("max_age_seconds", 172800)):
            warnings.append(f"{job['name']}:artifact_stale")
    try:
        from core.business_store import watchlist_counts
        active_count = watchlist_counts()["active"]
        details["watchlist"] = {
            "source_of_truth": "postgresql.watchlist",
            "active_count": active_count,
        }
    except Exception as exc:
        warnings.append(f"watchlist_read:{exc}")
    try:
        import shutil
        disk = {}
        for drive in config.get("disk_paths", ["C:/", "D:/"]):
            usage = shutil.disk_usage(drive)
            free_pct = usage.free / usage.total * 100.0
            disk[drive] = {"free_bytes": usage.free, "free_percent": round(free_pct, 2)}
            if free_pct < float(config.get("disk_down_percent", 8)):
                failures.append(f"disk:{drive}:free={free_pct:.1f}%")
            elif free_pct < float(config.get("disk_degraded_percent", 15)):
                warnings.append(f"disk:{drive}:free={free_pct:.1f}%")
        details["disk"] = disk
    except Exception as exc:
        warnings.append(f"disk_check:{exc}")
    details["failures"] = failures
    details["warnings"] = warnings
    if failures:
        return CheckResult("DOWN", "; ".join(failures), observed_at, details)
    if warnings:
        return CheckResult("DEGRADED", "; ".join(warnings), observed_at, details)
    return CheckResult("HEALTHY", "All business artifacts and locks are healthy", observed_at, details)


def run_once(config: Dict[str, Any], logger: logging.Logger) -> CheckResult:
    state_path = Path(config["state_path"])
    previous = read_supervisor_state(state_path)
    old = previous.get("l2", {}).get("status") if isinstance(previous.get("l2"), dict) else None
    raw_result = evaluate_l2(config["l2"])
    result, debounce = stabilize_l2(raw_result, previous, config["l2"])
    business = evaluate_business(config.get("business", {}))
    snapshot = {
        "schema_version": 1,
        "observe_only": True,
        "updated_at": result.observed_at,
        "l2": asdict(result),
        "raw_l2": asdict(raw_result),
        "business": asdict(business),
        "debounce": debounce,
        "managed_services": [windows_service_state(name) for name in config["managed_services"]],
    }
    atomic_write_json(state_path, snapshot)
    if old != result.status:
        logger.warning("L2 transition %s -> %s: %s", old or "UNKNOWN", result.status, result.reason)
        if should_notify_transition(old, result.status):
            TransitionNotifier(config, logger).send(old, result)
        else:
            logger.info(
                "L2 notification suppressed for equivalent health states: %s -> %s",
                old or "UNKNOWN",
                result.status,
            )
    else:
        logger.info("L2 status=%s reason=%s", result.status, result.reason)
    return result


def acquire_lock(path: Path = LOCK_PATH) -> int:
    """Guarantee one supervisor writer/dispatcher across all launch paths."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("ascii"))
        return fd
    except FileExistsError:
        try:
            import psutil  # type: ignore

            pid = int(path.read_text(encoding="ascii").strip())
            process = psutil.Process(pid)
            if process.is_running():
                raise RuntimeError(f"openclaw supervisor already running pid={pid}")
        except (ValueError, OSError, psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        path.unlink(missing_ok=True)
        return acquire_lock(path)


def release_lock(fd: int, path: Path = LOCK_PATH) -> None:
    try:
        os.close(fd)
    finally:
        try:
            if path.read_text(encoding="ascii").strip() == str(os.getpid()):
                path.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenClaw observe-first supervisor")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    config = load_config(args.config)
    logger = setup_logging(Path(config["log_path"]), int(config["log_max_bytes"]), int(config["log_backup_count"]))
    from services.supervisor.notification_dispatcher import NotificationDispatcher

    dispatcher = NotificationDispatcher(
        webhook_env=config.get("webhook_env", "OPENCLAW_FEISHU_WEBHOOK"), logger=logger
    )
    try:
        lock_fd = acquire_lock()
    except RuntimeError as exc:
        logger.info("supervisor duplicate launch rejected: %s", exc)
        return 0
    logger.info("supervisor starting observe_only=true config=%s", args.config)
    try:
        while True:
            try:
                run_once(config, logger)
                if not args.once:
                    dispatch_stats = dispatcher.drain()
                    if any(dispatch_stats[key] for key in ("sent", "suppressed", "retried", "deadletter")):
                        logger.info("notification dispatcher stats=%s", dispatch_stats)
            except Exception:
                logger.exception("supervisor check failed")
            if args.once:
                return 0
            time.sleep(int(config["check_interval_seconds"]))
    finally:
        release_lock(lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())
