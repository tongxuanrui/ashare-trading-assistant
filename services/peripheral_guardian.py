# -*- coding: utf-8 -*-
"""Single-owner guardian for OpenClaw peripheral Python services.

It never manages the L2 MQTT process (owned by the Windows service) and never
touches the locked selection engines.  Commands are read from a local config,
started hidden, debounced, and rate-limited.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.storage_guard import inspect_storage
CONFIG = ROOT / "config" / "peripheral_services.json"
STATE = ROOT / "logs" / "peripheral_guardian_state.json"
LOCK = ROOT / "logs" / "peripheral_guardian.lock"


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
            handle.flush(); os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def _processes(fragment: str) -> list[int]:
    import psutil
    matches = []
    wanted = fragment.replace("\\", "/").lower()
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if str(process.info.get("name") or "").lower() not in {"python.exe", "pythonw.exe", "python"}:
                continue
            command = " ".join(process.info.get("cmdline") or []).replace("\\", "/").lower()
            if wanted in command:
                matches.append(int(process.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return matches


def _health(path: str | None, stale_seconds: int, building_stale_seconds: int | None = None) -> dict:
    if not path:
        return {"ok": True, "reason": "process_only"}
    target = Path(path)
    try:
        payload = json.loads(target.read_text(encoding="utf-8-sig"))
        status = str(payload.get("status") or payload.get("service_status") or "").lower()
        stamp = payload.get("heartbeat_at") or payload.get("updated_at")
        if status == "building":
            stamp = stamp or payload.get("started_at")
        if not isinstance(stamp, str) or not stamp:
            return {"ok": False, "reason": "health timestamp missing", "status": status}
        updated = datetime.fromisoformat(stamp)
        if updated.tzinfo:
            updated = updated.astimezone().replace(tzinfo=None)
        age = max(0.0, (datetime.now() - updated).total_seconds())
        limit = int(building_stale_seconds or stale_seconds) if status == "building" else stale_seconds
        return {"ok": age <= limit and status not in {"error", "failed", "down"},
                "age_seconds": round(age, 1), "stale_limit_seconds": limit, "status": status}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


def _start(component: dict) -> int:
    command = [sys.executable, *component["args"]]
    log = Path(component["log_path"]); log.parent.mkdir(parents=True, exist_ok=True)
    handle = log.open("a", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    process = subprocess.Popen(command, cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT, creationflags=flags)
    handle.close()
    return process.pid


def _notify(name: str, old: str | None, new: str, reason: str, incident_id: str | None) -> None:
    old_healthy = old == "HEALTHY"
    new_healthy = new == "HEALTHY"
    if old is None or old_healthy == new_healthy:
        return
    try:
        from core.notification_gateway import enqueue_text
        event = "recovered" if new_healthy else "failed"
        enqueue_text(
            f"{name}: {old or 'UNKNOWN'} -> {new}\n{reason}\n{datetime.now().astimezone().isoformat(timespec='seconds')}",
            title="OpenClaw peripheral recovered" if new == "HEALTHY" else "OpenClaw peripheral alert",
            source="peripheral_guardian", event_type="peripheral_transition",
            severity="info" if new == "HEALTHY" else "critical",
            dedup_key=f"peripheral:{name}:{incident_id or 'current'}:{event}",
            cooldown_seconds=86400,
        )
    except Exception:
        pass


def run_once(config: dict) -> dict:
    try:
        previous = json.loads(STATE.read_text(encoding="utf-8-sig"))
    except Exception:
        previous = {}
    now = time.time(); output = {"updated_at": datetime.now().astimezone().isoformat(timespec="seconds"), "components": {}}
    for component in config.get("components", []):
        name = component["name"]
        pids = _processes(component["match_fragment"])
        health = _health(
            component.get("health_path"),
            int(component.get("health_stale_seconds", 180)),
            int(component.get("building_stale_seconds", component.get("health_stale_seconds", 180))),
        )
        old_entry = (previous.get("components") or {}).get(name, {})
        last_start = float(old_entry.get("last_start_epoch") or 0)
        start_attempts = int(old_entry.get("start_attempts") or 0)
        circuit_until = float(old_entry.get("circuit_until_epoch") or 0)
        healthy_checks = 0
        status, reason, started_pid = "HEALTHY", "process and business heartbeat healthy", None
        if len(pids) > 1:
            status, reason = "DEGRADED", f"duplicate processes detected: {pids}"
        elif not pids:
            status, reason = "DOWN", "process missing"
            max_attempts = max(1, int(component.get("max_start_attempts", 3)))
            if circuit_until and now >= circuit_until:
                start_attempts = 0; circuit_until = 0
            if start_attempts >= max_attempts:
                if not circuit_until:
                    circuit_until = now + int(component.get("start_circuit_seconds", 1800))
                reason = f"process missing; start circuit open after {start_attempts} attempts"
            elif (component.get("restart_on_missing", True)
                  and now - last_start >= int(component.get("restart_cooldown_seconds", 60))):
                started_pid = _start(component); last_start = now; start_attempts += 1
                status, reason = "RECOVERING", f"started pid={started_pid}; attempt={start_attempts}/{max_attempts}"
        elif not health.get("ok"):
            # Business errors are owned by the service's own backoff/circuit.
            # Never kill a live process merely because its business health failed.
            status, reason = "DEGRADED", f"business heartbeat unhealthy: {health}"
            start_attempts = 0; circuit_until = 0
        else:
            start_attempts = 0; circuit_until = 0
            required = max(1, int(component.get("recovery_confirm_checks", 10)))
            if old_entry.get("status") not in (None, "HEALTHY"):
                healthy_checks = int(old_entry.get("healthy_checks") or 0) + 1
                if healthy_checks < required:
                    status, reason = "RECOVERING", f"healthy confirmation {healthy_checks}/{required}"
            else:
                healthy_checks = required
        old_status = old_entry.get("status")
        incident_id = old_entry.get("incident_id")
        if status != "HEALTHY" and not incident_id:
            incident_id = datetime.now().strftime("%Y%m%d%H%M%S")
        entry = {
            "status": status, "reason": reason, "pids": pids,
            "started_pid": started_pid, "last_start_epoch": last_start,
            "start_attempts": start_attempts, "circuit_until_epoch": circuit_until,
            "healthy_checks": healthy_checks, "incident_id": incident_id,
            "health": health,
        }
        output["components"][name] = entry
        if config.get("notifications_enabled", False):
            _notify(name, old_status, status, reason, incident_id)
        if status == "HEALTHY":
            entry["incident_id"] = None
    storage = inspect_storage()
    storage_status = "HEALTHY" if storage.state == "OK" else ("DEGRADED" if storage.state == "WARN" else "DOWN")
    old_storage = (previous.get("components") or {}).get("storage", {})
    incident_id = old_storage.get("incident_id")
    if storage_status != "HEALTHY" and not incident_id:
        incident_id = datetime.now().strftime("%Y%m%d%H%M%S")
    storage_entry = {"status":storage_status,"reason":storage.reason,
                     "incident_id":incident_id,"health":storage.to_dict()}
    output["components"]["storage"] = storage_entry
    if config.get("notifications_enabled", False):
        _notify("storage",old_storage.get("status"),storage_status,storage.reason,incident_id)
    if storage_status == "HEALTHY": storage_entry["incident_id"] = None
    atomic_json(STATE, output)
    return output


def acquire_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("ascii")); return fd
    except FileExistsError:
        try:
            import psutil
            pid = int(LOCK.read_text(encoding="ascii"))
            if psutil.pid_exists(pid):
                raise RuntimeError(f"peripheral guardian already running pid={pid}")
        except ValueError:
            pass
        LOCK.unlink(missing_ok=True)
        return acquire_lock()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(CONFIG))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    if args.once:
        print(json.dumps(run_once(config), ensure_ascii=False, indent=2)); return 0
    fd = acquire_lock()
    try:
        while True:
            run_once(config)
            time.sleep(max(15, int(config.get("check_interval_seconds", 30))))
    finally:
        os.close(fd); LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
