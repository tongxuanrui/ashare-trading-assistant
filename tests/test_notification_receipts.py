"""Offline custom-bot receipt and queue recovery checks."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import sys
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest

from core.notification_gateway import enqueue_text
from services.supervisor.notification_dispatcher import NotificationDispatcher


def response(body, status=200):
    result = MagicMock()
    result.__enter__.return_value.status = status
    result.__enter__.return_value.read.return_value = body
    return result


@pytest.fixture
def channel(tmp_path, monkeypatch):
    post = MagicMock()
    monkeypatch.setenv("MOCK_WEBHOOK", "https://example.invalid/never-send")
    monkeypatch.setattr("services.supervisor.notification_dispatcher.request.urlopen", post)

    def dispatcher(**options):
        return NotificationDispatcher(
            queue_root=tmp_path, state_path=tmp_path / "state.json", webhook_env="MOCK_WEBHOOK",
            review_envelope=lambda item: {"action": "pass", "payload": item["payload"]}, **options,
        )

    assert enqueue_text("offline", source="test", queue_root=tmp_path)
    return dispatcher, post


def one(folder):
    path, = folder.glob("*.json")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("body", [
    b'{"code":0}', b'{"StatusCode":0}', b'{"code":0,"StatusCode":0,"msg":"success"}',
])
def test_explicit_success_only(channel, body):
    dispatcher, post = channel
    post.return_value = response(body)
    sender = dispatcher()
    stats = sender.drain()
    assert stats["sent"] == 1
    assert stats["pending"] == stats["awaiting_review"] == stats["retried"] == 0
    assert one(next(sender.sent.iterdir()))["outcome"] == "sent"
    assert dispatcher().drain()["sent"] == 0
    post.assert_called_once()


@pytest.mark.parametrize("body", [
    b"", b"{}", b"not json", b"[]", b"null", b'{"code":null}', b'{"code":false}',
    b'{"code":"0"}', b'{"code":0.01}', b'{"code":0.0}', b'{"code":1,"code":0}',
    b'{"code":0,"StatusCode":1}', b'{"code":123,"StatusCode":0}', b'{"msg":"success"}',
    b'{"code":0,"msg":"\xff"}', b'{"code":0,"data":NaN}',
])
def test_uncertain_response_stays_on_hold_across_restarts(channel, body):
    dispatcher, post = channel
    post.return_value = response(body)
    sender = dispatcher(max_attempts=1)
    stats = sender.drain()
    assert stats["unconfirmed"] == stats["awaiting_review"] == 1
    assert stats["sent"] == stats["retried"] == stats["deadletter"] == stats["pending"] == 0
    assert one(sender.unconfirmed)["outcome"] == "unconfirmed"
    assert not json.loads(sender.state_path.read_text(encoding="utf-8"))["sent_dedup"]
    again = dispatcher().drain()
    assert again["unconfirmed"] == 0 and again["awaiting_review"] == 1
    post.assert_called_once()


@pytest.mark.parametrize("body", [b'{"code":11232}', b'{"StatusCode":123}'])
def test_explicit_rejection_backs_off_then_reaches_deadletter(channel, body):
    dispatcher, post = channel
    sender = dispatcher(max_attempts=2)
    now = datetime.now(timezone.utc)
    sender._now = lambda: now
    post.return_value = response(body)
    assert sender.drain()["retried"] == 1
    assert one(sender.pending)["attempts"] == 1
    assert sender.drain()["pending"] == 1
    post.assert_called_once()
    now += timedelta(seconds=3)
    assert sender.drain()["deadletter"] == 1
    assert one(sender.deadletter)["attempts"] == 2
    assert post.call_count == 2


@pytest.mark.parametrize("status,body,metric", [
    (429, b'{"code":11232}', "retried"), (500, b'{"code":0}', "unconfirmed"),
    (502, b"<html>Bad Gateway</html>", "unconfirmed"), (403, b"", "unconfirmed"),
])
def test_http_errors_need_a_business_code_for_retry(channel, status, body, metric):
    dispatcher, post = channel
    post.side_effect = HTTPError("https://example.invalid/", status, "", {}, BytesIO(body))
    stats = dispatcher().drain()
    assert stats[metric] == 1 and stats["sent"] == 0


def test_timeout_is_redacted_and_blocks_equivalent_messages(channel, tmp_path, caplog):
    dispatcher, post = channel
    sender = dispatcher()
    post.side_effect = TimeoutError("private-webhook-url")
    assert enqueue_text("offline", source="test", queue_root=tmp_path)
    stats = sender.drain()
    assert stats["unconfirmed"] == stats["suppressed"] == 1
    assert enqueue_text("offline", source="test", queue_root=tmp_path)
    assert dispatcher().drain()["suppressed"] == 1
    post.assert_called_once()
    assert "private-webhook-url" not in caplog.text
    assert all("private-webhook-url" not in p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.json"))


@pytest.mark.parametrize("delivered", [True, False])
def test_resolution_never_posts_and_can_only_be_used_once(channel, delivered, tmp_path):
    dispatcher, post = channel
    sender = dispatcher()
    post.side_effect = [response(b""), response(b'{"code":0}')]
    sender.drain()
    notification = one(sender.unconfirmed)
    message_id = notification["id"]
    # A second copy could have entered the queue between dispatch and confirmation.
    assert enqueue_text("offline", source="test", queue_root=tmp_path)
    decision = dispatcher().resolve_unconfirmed(message_id, delivered=delivered)
    assert decision["outcome"] == ("confirmed" if delivered else "requeued")
    post.assert_called_once()
    with pytest.raises(ValueError):
        sender.resolve_unconfirmed(message_id, delivered=False)
    archived = [json.loads(path.read_text(encoding="utf-8"))["outcome"] for path in sender.sent.rglob("*.json")]
    assert "suppressed_unconfirmed_duplicate" in archived
    if delivered:
        assert "confirmed" in archived
    else:
        assert one(sender.pending)["manual_resolution"]["delivered"] is False
    assert dispatcher().drain()["sent"] == (0 if delivered else 1)
    assert post.call_count == (1 if delivered else 2)
    assert not list(sender.pending.glob("*.json"))


def test_resolution_checks_id_and_decision(channel):
    dispatcher, post = channel
    sender = dispatcher()
    with pytest.raises(ValueError):
        sender.resolve_unconfirmed("../pending/message", delivered=True)
    with pytest.raises(ValueError):
        sender.resolve_unconfirmed("id", delivered="false")
    post.assert_not_called()


@pytest.mark.parametrize(("decision", "expected"), [("received", "confirmed"), ("not-received", "requeued")])
def test_cli_resolves_without_a_webhook(channel, decision, expected, monkeypatch, capsys, tmp_path):
    from ashare_assistant.__main__ import main

    dispatcher, post = channel
    post.return_value = response(b"{}")
    sender = dispatcher()
    sender.drain()
    message_id = one(sender.unconfirmed)["id"]
    monkeypatch.delenv("OPENCLAW_FEISHU_WEBHOOK", raising=False)
    monkeypatch.setattr(sys, "argv", ["ashare_assistant", "resolve", "--dir", str(tmp_path),
                                     "--id", message_id, "--outcome", decision])
    assert main() == 0
    assert json.loads(capsys.readouterr().out) == {"id": message_id, "outcome": expected}
    assert not list(sender.unconfirmed.glob("*.json"))
    assert bool(list(sender.pending.glob("*.json"))) == (decision == "not-received")
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    post.assert_called_once()


def test_retry_is_suppressed_if_an_equivalent_copy_succeeded(channel, tmp_path):
    dispatcher, post = channel
    sender = dispatcher()
    now = datetime.now(timezone.utc)
    sender._now = lambda: now
    post.side_effect = [response(b'{"code":1}'), response(b'{"code":0}')]
    assert sender.drain()["retried"] == 1
    assert enqueue_text("offline", source="test", queue_root=tmp_path)
    assert sender.drain()["sent"] == 1
    now += timedelta(seconds=3)
    assert sender.drain()["suppressed"] == 1
    assert post.call_count == 2


def test_successful_retry_suppresses_a_queued_copy_even_beyond_batch(channel, tmp_path):
    dispatcher, post = channel
    sender = dispatcher()
    now = datetime.now(timezone.utc)
    sender._now = lambda: now
    post.side_effect = [response(b'{"code":1}'), response(b'{"code":0}')]
    assert sender.drain()["retried"] == 1
    assert enqueue_text("offline", source="test", queue_root=tmp_path)
    now += timedelta(seconds=3)
    stats = sender.drain(max_batch=1)
    assert stats["sent"] == stats["suppressed"] == 1
    assert stats["pending"] == 0
    assert sender.drain()["sent"] == 0
    assert post.call_count == 2


def test_manual_confirmation_preserves_existing_cooldown(channel, tmp_path):
    dispatcher, post = channel
    sender = dispatcher()
    post.return_value = response(b"")
    sender.drain()
    sender.resolve_unconfirmed(one(sender.unconfirmed)["id"], delivered=True)
    assert enqueue_text("offline", source="test", queue_root=tmp_path, cooldown_seconds=60)
    assert dispatcher().drain()["suppressed"] == 1
    post.assert_called_once()


def test_interruption_during_post_leaves_recoverable_record(channel):
    dispatcher, post = channel
    post.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        dispatcher().drain()
    stats = dispatcher().drain()
    assert stats["pending"] == 0 and stats["awaiting_review"] == 1
    post.assert_called_once()


def test_archive_failure_after_acceptance_cannot_retry(channel, monkeypatch):
    dispatcher, post = channel
    sender = dispatcher()
    post.return_value = response(b'{"code":0}')
    monkeypatch.setattr(sender, "_archive", MagicMock(side_effect=OSError("full disk")))
    with pytest.raises(OSError):
        sender.drain()
    stats = dispatcher().drain()
    assert stats["pending"] == 0 and stats["awaiting_review"] == 1
    post.assert_called_once()


def test_queue_is_exclusive_and_unlocks_after_worker_stops(channel):
    dispatcher, post = channel
    with dispatcher()._queue_lock():
        with pytest.raises(OSError, match="cannot lock"):
            dispatcher().drain()
    post.return_value = response(b'{"code":0}')
    assert dispatcher().drain()["sent"] == 1
    post.assert_called_once()
