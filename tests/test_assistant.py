import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ashare_assistant.__main__ import demo, queue_report, tasks
from core.notification_gateway import is_managed_webhook
from services.supervisor.notification_dispatcher import NotificationDispatcher


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class AssistantTests(unittest.TestCase):
    def test_review_html_cannot_overwrite_signal_or_receipt_inputs(self):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / (name + ".html") for name in ("signals", "receipts")]
            original = [(EXAMPLES / name).read_bytes() for name in ("signals.csv", "receipts.csv")]
            for source, data in zip(paths, original):
                source.write_bytes(data)
            for target in paths:
                result = subprocess.run(
                    [sys.executable, "-m", "ashare_assistant", "review", "--signals", str(paths[0]),
                     "--receipts", str(paths[1]), "--html", str(target)],
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(target.read_bytes(), original[paths.index(target)])

    def test_demo_composes_original_modules(self):
        result = demo()
        self.assertEqual(result["mode"], "synthetic_demo")
        self.assertEqual(result["market"]["market_state"], "trend_up")
        self.assertEqual(result["market"]["breadth_count"], 4500)
        self.assertEqual(result["risk"]["risk_level"], "Medium")
        self.assertEqual(result["data_check"]["missing_records"], 0)
        self.assertEqual(result["historical_outcome"]["status"], "complete")
        self.assertEqual(result["trade_review"]["signals"][0]["sample_status"], "CLOSED_VERIFIED")

    def test_demo_exports_html_with_review_and_market_sections(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports" / "demo.html"
            run = subprocess.run(
                [sys.executable, "-m", "ashare_assistant", "demo", "--html", str(output)],
                cwd=EXAMPLES.parent, capture_output=True, check=True,
            )
            page = output.read_text(encoding="utf-8")
            self.assertIn(b"HTML report:", run.stdout)
            self.assertNotIn(b"Legacy openclaw.db", run.stderr)
            self.assertIn("内置虚构数据", page)
            self.assertIn("缺少成交回执", page)
            self.assertNotIn(">0 / 0</td>", page)
            self.assertIn("+27.50", page)
            self.assertIn("历史信号回看", page)
            self.assertIn("成功概率为 60%", page)
            self.assertIn("失败时损失比例为 6%", page)
            self.assertNotIn("风险概率", page)
            self.assertIn("盘面规则评分", page)
            self.assertIn("未核对交易日历", page)
            self.assertNotIn("<script", page)

    def test_review_only_matches_full_demo_and_explains_missing_dependencies(self):
        command = [sys.executable, "-S", "-m", "ashare_assistant", "demo"]
        result = subprocess.run([*command, "--review-only"], cwd=EXAMPLES.parent,
                                capture_output=True, check=True)
        sample = json.loads(result.stdout)
        full = demo()
        self.assertEqual(set(sample), {"mode", "trade_review"})
        self.assertEqual(sample["mode"], full["mode"])
        self.assertEqual(sample["trade_review"]["signals"][0]["realized_net_pnl"], "27.50")
        self.assertIsNone(sample["trade_review"]["signals"][1]["realized_net_pnl"])
        self.assertEqual(sample["trade_review"]["inputs"], full["trade_review"]["inputs"])
        without_deps = subprocess.run(command, cwd=EXAMPLES.parent, capture_output=True)
        self.assertEqual(without_deps.returncode, 2)
        self.assertIn(b"demo --review-only", without_deps.stderr)
        self.assertIn(b"pip install -r requirements.txt", without_deps.stderr)

    def test_demo_navigation_reflects_the_actual_report(self):
        from ashare_assistant.report import render_report

        data = demo(review_only=True)
        report = data["trade_review"]
        page = render_report(report, demo=data)
        self.assertIn("成交对账示例", page)
        self.assertIn("换成自己的 CSV 文件", page)
        self.assertIn('href="#first-pending"', page)
        self.assertEqual(page.count('id="first-pending"'), 1)
        self.assertIn("2.50 元", page)
        self.assertNotIn("<script", page)
        report["signals"].pop()
        custom = render_report(report)
        self.assertNotIn('href="#first-pending"', custom)
        self.assertNotIn('id="first-pending"', custom)
        self.assertNotIn("换成自己的 CSV 文件", custom)
        self.assertIn("本地导入数据", custom)

    def test_html_review_escapes_imported_ids_and_leaves_missing_fees_unknown(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            signals, receipts = root / "signals.csv", root / "receipts.csv"
            signal_id = "<review&check>"
            signals.write_text(
                (EXAMPLES / "signals.csv").read_text(encoding="utf-8").replace("demo-closed", signal_id),
                encoding="utf-8",
            )
            receipts.write_text(
                (EXAMPLES / "receipts.csv").read_text(encoding="utf-8")
                .replace("demo-closed", signal_id)
                .replace("1030.00,1,0.50", "1030.00,,0.50"),
                encoding="utf-8",
            )
            output = root / "review.html"
            command = [sys.executable, "-m", "ashare_assistant", "review",
                       "--signals", str(signals), "--receipts", str(receipts), "--html"]
            subprocess.run([*command, str(output)], cwd=EXAMPLES.parent, capture_output=True, check=True)
            page = output.read_text(encoding="utf-8")
            self.assertIn("&lt;review&amp;check&gt;", page)
            self.assertNotIn(signal_id, page)
            self.assertIn("费用待核对", page)
            self.assertIn("缺少佣金", page)
            self.assertIn("回查账单", page)
            self.assertEqual(page.count('id="first-pending"'), 1)
            self.assertNotIn("内置虚构数据", page)
            self.assertIn('<dd class="metric-value">—</dd>', page)
            self.assertNotIn("+27.50", page)
            self.assertNotIn("历史信号回看", page)

            original = receipts.read_bytes()
            invalid = subprocess.run([*command, str(receipts)], cwd=EXAMPLES.parent, capture_output=True)
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(receipts.read_bytes(), original)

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
