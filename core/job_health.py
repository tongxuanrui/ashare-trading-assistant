# -*- coding: utf-8 -*-
"""Machine-readable business artifact records for scheduled jobs."""
from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


DEFAULT_DIR = Path("./data/job_health")


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_job_health(job: str, payload: dict, directory: Path = DEFAULT_DIR) -> Path:
    target = directory / f"{job}.json"
    atomic_json(target, {"schema_version": 1, "job": job, **payload})
    return target


@contextmanager
def job_run(job: str, trade_date: str | None = None, directory: Path = DEFAULT_DIR):
    started = datetime.now().astimezone()
    state = {
        "trade_date": trade_date or started.date().isoformat(),
        "status": "running",
        "started_at": started.isoformat(timespec="seconds"),
        "completed_at": None,
        "input_dates": {},
        "output_count": None,
        "artifact": None,
        "error": None,
    }
    write_job_health(job, state, directory)
    try:
        yield state
        state["status"] = "success"
    except Exception as exc:
        state["status"] = "failed"
        state["error"] = f"{type(exc).__name__}: {exc}"[:4000]
        raise
    finally:
        state["completed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        write_job_health(job, state, directory)

