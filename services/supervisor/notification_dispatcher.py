"""The sole Feishu network egress for OpenClaw notifications."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
from typing import Any, Callable, Dict, Optional
from urllib import request


ROOT = Path(__file__).resolve().parents[2]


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
        self.sent = self.queue_root / "sent"
        self.deadletter = self.queue_root / "deadletter"
        self.state_path = Path(state_path or ROOT / "logs" / "notification_dispatcher_state.json")
        self.webhook_env = webhook_env
        self.logger = logger or logging.getLogger("openclaw.notification_dispatcher")
        self.max_attempts = max_attempts
        self._post_override = post_payload
        self._review_override = review_envelope
        for folder in (self.pending, self.sent, self.deadletter):
            folder.mkdir(parents=True, exist_ok=True)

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

    def _post(self, payload: Dict[str, Any]) -> bool:
        if self._post_override:
            return bool(self._post_override(payload))
        webhook = os.environ.get(self.webhook_env, "").strip()
        if not webhook:
            raise RuntimeError(f"service environment {self.webhook_env} is empty")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = request.Request(webhook, data=body, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
        with request.urlopen(req, timeout=10) as response:
            response_body = response.read().decode("utf-8", "replace")
            if not 200 <= response.status < 300:
                return False
        try:
            result = json.loads(response_body)
            code = result.get("code", result.get("StatusCode", 0))
            return int(code) == 0
        except (ValueError, TypeError):
            return True

    def _is_duplicate(self, envelope: Dict[str, Any], state: Dict[str, Any]) -> bool:
        cooldown = int(envelope.get("cooldown_seconds") or 0)
        if cooldown <= 0:
            return False
        previous = state.get("sent_dedup", {}).get(envelope.get("dedup_key"))
        if not previous:
            return False
        try:
            return self._now() - datetime.fromisoformat(previous) < timedelta(seconds=cooldown)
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

    def drain(self, max_batch: int = 50) -> Dict[str, int]:
        state = self._load_state()
        stats = {
            "sent": 0, "suppressed": 0, "expired": 0,
            "retried": 0, "deadletter": 0, "pending": 0,
        }
        for path in sorted(self.pending.glob("*.json"))[:max_batch]:
            envelope = None
            try:
                envelope = json.loads(path.read_text(encoding="utf-8-sig"))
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
                if self._post(envelope["payload"]):
                    state.setdefault("sent_dedup", {})[envelope["dedup_key"]] = self._now().isoformat(timespec="seconds")
                    self._archive(path, envelope, "sent")
                    stats["sent"] += 1
                    continue
                raise RuntimeError("Feishu returned an unsuccessful response")
            except Exception as exc:
                if not isinstance(envelope, dict):
                    envelope = {"attempts": 0, "last_error": str(exc)}
                envelope["attempts"] = int(envelope.get("attempts") or 0) + 1
                envelope["last_error"] = str(exc)
                if envelope["attempts"] >= self.max_attempts:
                    self._archive(path, envelope, "deadletter")
                    stats["deadletter"] += 1
                else:
                    delay = min(300, 2 ** envelope["attempts"])
                    envelope["next_attempt_at"] = (self._now() + timedelta(seconds=delay)).isoformat(timespec="seconds")
                    self._write_json(path, envelope)
                    stats["retried"] += 1
                state["last_error"] = str(exc)
                self.logger.error("notification dispatch failed file=%s error=%s", path.name, exc)
            finally:
                envelope = None
        state["last_run_at"] = self._now().isoformat(timespec="seconds")
        state["last_stats"] = stats
        if stats["sent"]:
            state["last_error"] = None
        stats["pending"] = len(list(self.pending.glob("*.json")))
        self._write_json(self.state_path, state)
        return stats
