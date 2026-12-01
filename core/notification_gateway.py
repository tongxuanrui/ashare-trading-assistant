"""Single ingress for every OpenClaw outbound notification.

Business code never performs HTTP here.  It atomically persists an envelope;
the Supervisor is the only process allowed to deliver envelopes to Feishu.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, Optional
from urllib import request as urlrequest
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QUEUE_ROOT = ROOT / "queue" / "notifications"
DEFAULT_DISPATCHER_STATE = ROOT / "logs" / "notification_dispatcher_state.json"


def is_managed_webhook(url: Optional[str]) -> bool:
    """Route the configured Feishu target through the notification queue."""
    configured_url = os.environ.get("OPENCLAW_FEISHU_WEBHOOK", "").strip()
    return bool(configured_url and url and url.strip() == configured_url)


class QueuedResponse:
    """Small requests.Response-compatible result for legacy callers."""

    def __init__(self, queued: bool):
        self.status_code = 200 if queued else 503
        self.text = "queued" if queued else "queue_failed"
        self._queued = queued

    def json(self) -> Dict[str, Any]:
        return {"code": 0 if self._queued else 1, "msg": self.text}

    def raise_for_status(self) -> None:
        if not self._queued:
            raise RuntimeError("notification queue write failed")


def is_dispatcher_healthy(max_age_seconds: int = 120, state_path: Optional[Path] = None) -> bool:
    """Check the sole egress worker without probing the webhook from producers."""
    try:
        payload = json.loads(Path(state_path or DEFAULT_DISPATCHER_STATE).read_text(encoding="utf-8-sig"))
        last_run = datetime.fromisoformat(payload["last_run_at"])
        now = datetime.now(last_run.tzinfo or timezone.utc)
        return (now - last_run).total_seconds() <= max_age_seconds
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _atomic_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _default_dedup_key(source: str, event_type: str, payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
    return f"{source}:{event_type}:{digest}"


def enqueue_payload(
    payload: Dict[str, Any],
    *,
    source: str,
    event_type: str = "generic",
    severity: str = "info",
    dedup_key: Optional[str] = None,
    cooldown_seconds: int = 0,
    max_age_seconds: int = 0,
    metadata: Optional[Dict[str, Any]] = None,
    queue_root: Optional[Path] = None,
) -> bool:
    """Persist a Feishu payload and return once it is durably queued."""
    root = Path(queue_root or DEFAULT_QUEUE_ROOT)
    message_id = f"{datetime.now().strftime('%Y%m%d%H%M%S%f')}_{uuid4().hex}"
    envelope = {
        "schema_version": 1,
        "id": message_id,
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source": source,
        "event_type": event_type,
        "severity": severity,
        "dedup_key": dedup_key or _default_dedup_key(source, event_type, payload),
        "cooldown_seconds": max(0, int(cooldown_seconds)),
        "expires_at": (
            (
                datetime.now(timezone.utc).astimezone()
                + timedelta(seconds=max(0, int(max_age_seconds)))
            ).isoformat(timespec="seconds")
            if int(max_age_seconds) > 0
            else None
        ),
        "attempts": 0,
        "next_attempt_at": None,
        "metadata": metadata or {},
        "payload": payload,
    }
    try:
        _atomic_json(root / "pending" / f"{message_id}.json", envelope)
        return True
    except Exception:
        return False


def enqueue_text(
    content: str,
    *,
    source: str,
    title: Optional[str] = None,
    event_type: str = "text",
    severity: str = "info",
    dedup_key: Optional[str] = None,
    cooldown_seconds: int = 0,
    max_age_seconds: int = 0,
    metadata: Optional[Dict[str, Any]] = None,
    queue_root: Optional[Path] = None,
) -> bool:
    text = f"{title}\n{content}" if title else content
    payload = {"msg_type": "text", "content": {"text": text}}
    return enqueue_payload(
        payload,
        source=source,
        event_type=event_type,
        severity=severity,
        dedup_key=dedup_key,
        cooldown_seconds=cooldown_seconds,
        max_age_seconds=max_age_seconds,
        metadata=metadata,
        queue_root=queue_root,
    )


def enqueue_post(
    title: str,
    content: str,
    *,
    source: str,
    event_type: str = "post",
    severity: str = "info",
    dedup_key: Optional[str] = None,
    cooldown_seconds: int = 0,
    queue_root: Optional[Path] = None,
) -> bool:
    payload = {
        "msg_type": "post",
        "content": {
            "post": {
                "zh_cn": {
                    "title": title,
                    "content": [[{"tag": "text", "text": content}]],
                }
            }
        },
    }
    return enqueue_payload(
        payload,
        source=source,
        event_type=event_type,
        severity=severity,
        dedup_key=dedup_key,
        cooldown_seconds=cooldown_seconds,
        queue_root=queue_root,
    )


def enqueue_webhook(
    target_url: Optional[str] = None,
    *,
    json: Optional[Dict[str, Any]] = None,
    data: Any = None,
    source: str = "legacy",
    event_type: str = "legacy_webhook",
    **_: Any,
) -> QueuedResponse:
    """Requests-compatible adapter for calls known to use the managed target."""
    payload = json
    if payload is None and isinstance(data, dict):
        payload = data
    if not isinstance(payload, dict):
        return QueuedResponse(False)
    # Preserve explicitly configured non-managed webhooks exactly as external
    # compatibility behavior; only the approved target is forced through the
    # Supervisor queue.
    if target_url and not is_managed_webhook(target_url):
        try:
            body = __import__("json").dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urlrequest.Request(
                target_url,
                data=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            with urlrequest.urlopen(req, timeout=10) as response:
                return QueuedResponse(200 <= response.status < 300)
        except Exception:
            return QueuedResponse(False)
    return QueuedResponse(
        enqueue_payload(payload, source=source, event_type=event_type)
    )
