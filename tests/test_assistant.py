import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ashare_assistant.__main__ import demo, queue_report, tasks
from core.notification_gateway import is_managed_webhook
from services.supervisor.notification_dispatcher import NotificationDispatcher


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class AssistantTests(unittest.TestCase):
    def test_demo_composes_original_modules(self):
        result = demo()
        self.assertEqual(result["mode"], "synthetic_demo")
        self.assertEqual(result["market"]["market_state"], "trend_up")
        self.assertEqual(result["risk"]["risk_level"], "Medium")
        self.assertEqual(result["data_check"]["missing_records"], 0)
        self.assertEqual(result["historical_outcome"]["status"], "complete")
        self.assertEqual(result["trade_review"]["signals"][0]["sample_status"], "CLOSED_VERIFIED")

    def test_local_queue_and_dispatch_with_fake_delivery(self):
        with TemporaryDirectory() as directory:
            output = Path(directory)
            queue_report(EXAMPLES / "research_report.txt", output)
            files = list((output / "pending").glob("*.json"))
            self.assertEqual(len(files), 1)
            self.assertEqual(json.loads(files[0].read_text(encoding="utf-8"))["event_type"], "research_report")
            sent = []
            sender = NotificationDispatcher(
                queue_root=output,
                state_path=output / "dispatcher_state.json",
                post_payload=lambda payload: sent.append(payload) or True,
            )
            sender.drain()
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["msg_type"], "text")
            self.assertFalse(list((output / "pending").glob("*.json")))

    def test_managed_webhook_uses_the_configured_target(self):
        webhook = "https://example.invalid/feishu-test"
        with patch.dict(os.environ, {"OPENCLAW_FEISHU_WEBHOOK": ""}):
            self.assertFalse(is_managed_webhook(webhook))
        with patch.dict(os.environ, {"OPENCLAW_FEISHU_WEBHOOK": webhook}):
            self.assertTrue(is_managed_webhook(webhook))
            self.assertFalse(is_managed_webhook(webhook + "/other"))

    def test_schedule_lists_the_preserved_handlers(self):
        scheduled = tasks()
        self.assertTrue(scheduled["tasks"])
        self.assertTrue(all(entry["window"] in scheduled["windows"] for entry in scheduled["tasks"]))
