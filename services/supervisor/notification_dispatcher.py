"""The sole Feishu network egress for OpenClaw notifications."""

from __future__ import annotations

import copy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any, Callable, Dict, Optional
from urllib import request
from urllib.error import HTTPError


ROOT = Path(__file__).resolve().parents[2]


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate response fields")
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def _webhook_receipt(status: int, body: bytes) -> bool | None:
    """True = acknowledged, False = rejected, None = delivery cannot be determined."""
    try:
        result = json.loads(
            body.decode("utf-8-sig"), object_pairs_hook=_unique_fields, parse_constant=_invalid_constant
        )
    except ValueError:
        return None
    if not isinstance(result, dict):
        return None
    # Feishu and Lark use code. Legacy custom bots may only return StatusCode.
    codes = [result[key] for key in ("code", "StatusCode") if key in result]
    if not codes or any(type(code) is not int for code in codes) or len(set(codes)) != 1:
        return None
    if codes[0] != 0:
        return False
    return True if 200 <= status < 300 else None


class NotificationDispatcher:
    def __init__(
        self,
        *,
        queue_root: Optional[Path] = None,
        state_path: Optional[Path] = None,
        webhook_env: str = "OPENCLAW_FEISHU_WEBHOOK",
        logger: Optional[logging.Logger] = None,
        post_payload: Optional[Callable[[Dict[str, Any]], bool]] = None,
        review_envelope: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        max_attempts: int = 8,
    ):
        self.queue_root = Path(queue_root or ROOT / "queue" / "notifications")
        self.pending = self.queue_root / "pending"
        self.unconfirmed = self.queue_root / "unconfirmed"
        self.sent = self.queue_root / "sent"
        self.deadletter = self.queue_root / "deadletter"
        self.state_path = Path(state_path or ROOT / "logs" / "notification_dispatcher_state.json")
        self.webhook_env = webhook_env
        self.logger = logger or logging.getLogger("openclaw.notification_dispatcher")
        self.max_attempts = max_attempts
        self._post_override = post_payload
        self._review_override = review_envelope
        for folder in (self.pending, self.unconfirmed, self.sent, self.deadletter):
            folder.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _queue_lock(self):
        """Serialize local workers and manual decisions. The OS releases this on exit."""
        with (self.queue_root / ".dispatch.lock").open("a+b") as lock:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise OSError("cannot lock notification queue; check for another dispatcher") from exc
            yield

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc).astimezone()

    def _load_state(self) -> Dict[str, Any]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, TypeError):
            return {"sent_dedup": {}, "last_run_at": None, "last_error": None}

    def _write_json(self, path: Path, payload: Dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _post(self, payload: Dict[str, Any]) -> bool | None:
        if self._post_override:
            result = self._post_override(payload)
            return result if type(result) is bool else None
        webhook = os.environ.get(self.webhook_env, "").strip()
        if not webhook:
            raise RuntimeError(f"service environment {self.webhook_env} is empty")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = request.Request(webhook, data=body, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
        try:
            with request.urlopen(req, timeout=10) as response:
                return _webhook_receipt(response.status, response.read())
        except HTTPError as exc:
            with exc:
                return _webhook_receipt(exc.code, exc.read())

    def _is_duplicate(self, envelope: Dict[str, Any], state: Dict[str, Any]) -> bool:
        cooldown = int(envelope.get("cooldown_seconds") or 0)
        previous = state.get("sent_dedup", {}).get(envelope.get("dedup_key"))
        if not previous:
            return False
        try:
            sent_at = datetime.fromisoformat(previous)
            if cooldown > 0 and self._now() - sent_at < timedelta(seconds=cooldown):
                return True
            # A duplicate copy might have succeeded while this one was backing off.
            attempt = envelope.get("attempted_at") or envelope.get("created_at")
            return bool(envelope.get("attempts") and attempt and sent_at >= datetime.fromisoformat(attempt))
        except (ValueError, TypeError):
            return False

    def _is_expired(self, envelope: Dict[str, Any]) -> bool:
        expires_at = envelope.get("expires_at")
        if expires_at:
            try:
                return datetime.fromisoformat(expires_at) <= self._now()
            except (ValueError, TypeError):
                return True
        # Compatibility for entry signals queued before expiry metadata was
        # introduced.  A stale intraday entry observation must never be sent
        # after a dispatcher outage.
        if envelope.get("event_type") == "entry_observation":
            try:
                created = datetime.fromisoformat(envelope["created_at"])
                return self._now() - created > timedelta(minutes=10)
            except (KeyError, ValueError, TypeError):
                return True
        # A next-session market pool is time-sensitive.  Never deliver a stale
        # report from a previous evening after the dispatcher recovers.
        if envelope.get("event_type") == "daily_publish":
            try:
                created = datetime.fromisoformat(envelope["created_at"])
                return self._now() - created > timedelta(hours=6)
            except (KeyError, ValueError, TypeError):
                return True
        return False

    def _review(self, envelope: Dict[str, Any]) -> Dict[str, Any]:
        from core.codex_cli_reviewer import load_review_mode, review_notification_envelope

        mode = load_review_mode()
        previous = envelope.get("codex_review")
        if (
            isinstance(previous, dict)
            and previous.get("completed") is True
            and previous.get("mode") == mode
        ):
            return previous
        if self._review_override:
            return self._review_override(envelope)
        if mode == "shadow":
            snapshot = copy.deepcopy(envelope)
            threading.Thread(
                target=review_notification_envelope,
                args=(snapshot,),
                name="codex-shadow-notification-review",
                daemon=True,
            ).start()
            return {
                "action": "pass",
                "completed": True,
                "mode": "shadow",
                "background": True,
                "payload": envelope.get("payload"),
            }

        return review_notification_envelope(envelope)

    @staticmethod
    def _policy_suppression_reason(envelope: Dict[str, Any]) -> Optional[str]:
        """Reject known status noise and legacy unverified market reports."""
        source = str(envelope.get("source") or "")
        event_type = str(envelope.get("event_type") or "")
        severity = str(envelope.get("severity") or "info").lower()
        payload = envelope.get("payload") or {}
        content = payload.get("content") if isinstance(payload, dict) else {}
        text = content.get("text", "") if isinstance(content, dict) else ""
        if source == "notify_startup" and event_type.startswith("service_start:"):
            return "non_actionable_service_start"
        if source == "peripheral_guardian" and event_type == "peripheral_transition":
            return "peripheral_status_noise"
        if (
            source == "supervisor"
            and event_type == "l2_health_transition"
            and severity != "critical"
        ):
            return "noncritical_l2_status"
        if event_type == "text" and str(text).startswith("【早间市场周期"):
            return "legacy_market_brief_has_no_same_day_quality_contract"
        if event_type == "text" and (
            str(text).startswith("统一影子回填")
            or str(text).startswith("【v6.2 哨兵")
        ):
            return "legacy_research_report_has_no_publish_quality_contract"
        return None

    def _archive(self, source: Path, envelope: Dict[str, Any], outcome: str) -> None:
        envelope["outcome"] = outcome
        envelope["finished_at"] = self._now().isoformat(timespec="seconds")
        target_dir = self.sent / self._now().strftime("%Y%m%d") if outcome != "deadletter" else self.deadletter
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / source.name
        self._write_json(target, envelope)
        source.unlink(missing_ok=True)

    def _requeue(self, held: Path, envelope: dict) -> None:
        target = self.pending / held.name
        if target.exists():
            raise ValueError("pending notification with the same ID already exists")
        envelope.pop("outcome", None)
        self._write_json(held, envelope)
        held.replace(target)

    def _record_success(self, state: dict, envelope: dict) -> None:
        state.setdefault("sent_dedup", {})[envelope["dedup_key"]] = self._now().isoformat()
        self._write_json(self.state_path, state)

    def _suppress_pending_copies(self, envelope: dict, reason: str) -> int:
        """Cover copies enqueued while awaiting a retry or a human decision."""
        suppressed = 0
        for path in self.pending.glob("*.json"):
            try:
                copy_item = json.loads(path.read_text(encoding="utf-8-sig"))
            except ValueError:
                continue  # drain quarantines malformed envelopes
            if isinstance(copy_item, dict) and copy_item.get("dedup_key") == envelope["dedup_key"]:
                self._archive(path, copy_item, reason)
                suppressed += 1
        return suppressed

    def resolve_unconfirmed(self, message_id: str, *, delivered: bool) -> dict:
        """Record a human check. Requeue only on explicit non-delivery. Never POST."""
        if type(delivered) is not bool or not re.fullmatch(r"[A-Za-z0-9_-]+", message_id):
            raise ValueError("expected a notification ID and an explicit delivery decision")
        with self._queue_lock():
            held = self.unconfirmed / f"{message_id}.json"
            if not held.is_file():
                raise ValueError("unconfirmed notification not found")
            envelope = json.loads(held.read_text(encoding="utf-8-sig"))
            if envelope.get("id") != message_id:
                raise ValueError("unconfirmed notification ID mismatch")
            self._suppress_pending_copies(envelope, "suppressed_unconfirmed_duplicate")
            envelope["manual_resolution"] = {
                "delivered": delivered, "at": self._now().isoformat(timespec="seconds")
            }
            outcome = "confirmed" if delivered else "requeued"
            if delivered:
                self._record_success(self._load_state(), envelope)
                self._archive(held, envelope, outcome)
            else:
                envelope["next_attempt_at"] = None
                self._requeue(held, envelope)
            return {"id": message_id, "outcome": outcome}

    def drain(self, max_batch: int = 50) -> Dict[str, int]:
        with self._queue_lock():
            return self._drain_locked(max_batch)

    def _deliver(self, path: Path, envelope: dict, state: dict) -> str:
        # Move out of pending BEFORE the network call. Interruption at any
        # later step must leave a recoverable file, never an automatic retry.
        held = self.unconfirmed / path.name
        if held.exists():
            raise ValueError("unconfirmed notification with the same ID already exists")
        if not self._post_override and not os.environ.get(self.webhook_env, "").strip():
            raise ValueError(f"service environment {self.webhook_env} is empty")
        envelope["attempts"] = int(envelope.get("attempts") or 0) + 1
        envelope["attempted_at"] = self._now().isoformat()
        envelope["next_attempt_at"] = None
        envelope["outcome"] = "unconfirmed"
        envelope["last_error"] = "no confirmed webhook receipt"
        self._write_json(path, envelope)
        path.replace(held)
        try:
            result = self._post(envelope["payload"])
        except Exception as exc:
            # Transport errors can contain the secret webhook URL.
            envelope["last_error"] = f"webhook delivery uncertain ({type(exc).__name__})"
            self._write_json(held, envelope)
            return "unconfirmed"

        if result is True:
            envelope.pop("last_error")
            self._record_success(state, envelope)
            self._archive(held, envelope, "sent")
            return "sent"
        if result is not False:
            return "unconfirmed"
        envelope["last_error"] = "webhook rejected the notification"
        if envelope["attempts"] >= self.max_attempts:
            self._archive(held, envelope, "deadletter")
            return "deadletter"
        delay = min(300, 2 ** envelope["attempts"])
        envelope["next_attempt_at"] = (self._now() + timedelta(seconds=delay)).isoformat(timespec="seconds")
        self._requeue(held, envelope)
        return "retried"

    def _drain_locked(self, max_batch: int) -> Dict[str, int]:
        state = self._load_state()
        held_keys = {
            json.loads(path.read_text(encoding="utf-8-sig"))["dedup_key"]
            for path in self.unconfirmed.glob("*.json")
        }
        stats = {
            "sent": 0, "suppressed": 0, "expired": 0,
            "retried": 0, "deadletter": 0, "pending": 0,
            "unconfirmed": 0, "awaiting_review": 0,
        }
        for path in sorted(self.pending.glob("*.json"))[:max_batch]:
            if not path.exists():  # archived after an earlier successful retry
                continue
            envelope = None
            try:
                envelope = json.loads(path.read_text(encoding="utf-8-sig"))
                if (not isinstance(envelope, dict) or not envelope.get("dedup_key")
                        or not isinstance(envelope.get("payload"), dict)):
                    raise ValueError("invalid notification envelope")
                next_attempt = envelope.get("next_attempt_at")
                if next_attempt and datetime.fromisoformat(next_attempt) > self._now():
                    continue
                if self._is_expired(envelope):
                    self._archive(path, envelope, "expired")
                    stats["expired"] += 1
                    continue
                policy_reason = self._policy_suppression_reason(envelope)
                if policy_reason:
                    envelope["suppression_reason"] = policy_reason
                    self._archive(path, envelope, "suppressed_policy")
                    stats["suppressed"] += 1
                    continue
                if envelope["dedup_key"] in held_keys:
                    self._archive(path, envelope, "suppressed_unconfirmed_duplicate")
                    stats["suppressed"] += 1
                    continue
                if self._is_duplicate(envelope, state):
                    self._archive(path, envelope, "suppressed_duplicate")
                    stats["suppressed"] += 1
                    continue
                review = self._review(envelope)
                envelope["codex_review"] = review
                review_action = str(review.get("action") or "error")
                if review_action == "error":
                    envelope["suppression_reason"] = "codex_review_failed_closed"
                    self._archive(path, envelope, "suppressed_review_error")
                    stats["suppressed"] += 1
                    continue
                reviewed_payload = review.get("payload")
                if isinstance(reviewed_payload, dict):
                    envelope["payload"] = reviewed_payload
            except (ValueError, TypeError, KeyError) as exc:
                if not isinstance(envelope, dict):
                    envelope = {"attempts": 0}
                envelope["last_error"] = str(exc)
                self._archive(path, envelope, "deadletter")
                stats["deadletter"] += 1
                state["last_error"] = str(exc)
                continue

            outcome = self._deliver(path, envelope, state)
            stats[outcome] += 1
            if outcome == "unconfirmed":
                held_keys.add(envelope["dedup_key"])
            if outcome == "sent" and envelope["attempts"] > 1:
                stats["suppressed"] += self._suppress_pending_copies(envelope, "suppressed_duplicate")
            if outcome != "sent":
                state["last_error"] = envelope["last_error"]
                self.logger.warning("notification file=%s error=%s", path.name, envelope["last_error"])
        state["last_run_at"] = self._now().isoformat(timespec="seconds")
        state["last_stats"] = stats
        stats["pending"] = len(list(self.pending.glob("*.json")))
        stats["awaiting_review"] = len(list(self.unconfirmed.glob("*.json")))
        if stats["sent"] and not (stats["awaiting_review"] or stats["retried"] or stats["deadletter"]):
            state["last_error"] = None
        self._write_json(self.state_path, state)
        return stats
