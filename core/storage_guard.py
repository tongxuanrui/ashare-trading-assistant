# -*- coding: utf-8 -*-
"""Small read-only storage circuit breaker for non-critical peripheral jobs."""
from __future__ import annotations

import shutil
from dataclasses import asdict, dataclass
from pathlib import Path


DB_PATH = Path("./data/openclaw.db")
WAL_WARN_BYTES = 2 * 1024**3
WAL_STOP_BYTES = 5 * 1024**3
WAL_CLEANUP_BYTES = 1 * 1024**3  # Above 1GB, auto checkpoint
DISK_STOP_BYTES = 30 * 1024**3
DISK_EMERGENCY_BYTES = 20 * 1024**3


class StorageProtectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class StorageStatus:
    state: str
    reason: str
    wal_bytes: int
    disk_free_bytes: int
    noncritical_allowed: bool

    def to_dict(self) -> dict:
        return asdict(self)


def inspect_storage(db_path: str | Path = DB_PATH) -> StorageStatus:
    db = Path(db_path)
    wal = Path(str(db) + "-wal")
    wal_bytes = wal.stat().st_size if wal.exists() else 0
    disk_free = shutil.disk_usage(db.parent).free
    if disk_free < DISK_EMERGENCY_BYTES:
        return StorageStatus("EMERGENCY", "disk free below 20 GiB", wal_bytes, disk_free, False)
    if disk_free < DISK_STOP_BYTES:
        return StorageStatus("STOP", "disk free below 30 GiB", wal_bytes, disk_free, False)
    if wal_bytes > WAL_STOP_BYTES:
        return StorageStatus("STOP", "SQLite WAL above 5 GiB", wal_bytes, disk_free, False)
    if wal_bytes > WAL_WARN_BYTES:
        return StorageStatus("WARN", "SQLite WAL above 2 GiB", wal_bytes, disk_free, True)
    return StorageStatus("OK", "storage capacity healthy", wal_bytes, disk_free, True)


def require_noncritical_capacity(task_name: str, db_path: str | Path = DB_PATH) -> StorageStatus:
    status = inspect_storage(db_path)
    if not status.noncritical_allowed:
        raise StorageProtectionError(f"{task_name} blocked by storage guard: {status.reason}")
    return status
