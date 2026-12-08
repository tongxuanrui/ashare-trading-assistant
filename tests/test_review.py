import csv
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ashare_assistant.report import render_report
from trade_review.review import build_report


EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def read_fixture():
    with (EXAMPLES / "receipts.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def review_rows(self, rows):
        fields, _ = read_fixture()
        receipt_path = self.folder / "receipts.csv"
        with receipt_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fields)
            writer.writeheader()
            writer.writerows(rows)
        return build_report(EXAMPLES / "signals.csv", receipt_path)

    def test_example_closes_one_trade_and_keeps_unfilled_signal(self):
        report = build_report(EXAMPLES / "signals.csv", EXAMPLES / "receipts.csv")
        closed, waiting = report["signals"]
        self.assertEqual(closed["sample_status"], "CLOSED_VERIFIED")
        self.assertEqual(closed["realized_net_pnl"], Decimal("27.50"))
        self.assertEqual(waiting["sample_status"], "WAITING_FOR_RECEIPT")

    def test_blank_fee_remains_missing(self):
        _, rows = read_fixture()
        rows[-1]["tax"] = ""
        result = self.review_rows(rows)["signals"][0]
        self.assertEqual(result["sample_status"], "AWAITING_FEE_RECONCILIATION")
        self.assertEqual(result["missing_fee_fields"], ["tax"])
        self.assertIsNone(result["realized_net_pnl"])

    def test_same_day_sell_is_flagged(self):
        _, rows = read_fixture()
        rows[-1].update(trade_date=rows[0]["trade_date"], time="10:30:00")
        result = self.review_rows(rows)["signals"][0]
        self.assertEqual(result["sample_status"], "REVIEW_REQUIRED")
        self.assertIn("T1", result["ambiguity_note"])
        self.assertIsNone(result["realized_net_pnl"])

    def test_identical_duplicates_are_counted_once(self):
        _, rows = read_fixture()
        report = self.review_rows([*rows, dict(rows[0])])
        self.assertEqual(report["duplicate_receipts"], 1)
        self.assertEqual(report["signals"][0]["entry_filled_qty"], 100)

    def test_split_fills_close_only_after_all_shares_are_sold(self):
        _, (first_buy, first_sell) = read_fixture()
        second_buy = {
            **first_buy, "time": "09:36:00", "trade_id": "fill-b2",
            "filled_qty": "200", "fill_price": "11.00", "amount": "2200.00", "commission": "2.00",
        }
        partial_sell = {
            **first_sell, "filled_qty": "150", "fill_price": "12.00",
            "amount": "1800.00", "commission": "1.20", "tax": "0.90",
        }
        final_sell = {
            **partial_sell, "trade_date": "2026-01-08", "order_id": "order-s2", "trade_id": "fill-s2",
            "fill_price": "11.50", "amount": "1725.00", "tax": "0.86",
        }
        fills = [first_buy, second_buy, partial_sell]
        partial = self.review_rows(fills)["signals"][0]
        self.assertEqual(partial["sample_status"], "PARTIAL_EXIT_VERIFIED")
        self.assertEqual(partial["entry_filled_qty"], 300)
        self.assertEqual(partial["exit_filled_qty"], 150)
        self.assertEqual(partial["fees_total"], Decimal("5.10"))
        self.assertIsNone(partial["realized_net_pnl"])

        closed = self.review_rows([*fills, final_sell])["signals"][0]
        self.assertEqual(closed["sample_status"], "CLOSED_VERIFIED")
        self.assertEqual(closed["exit_filled_qty"], 300)
        self.assertEqual(closed["fees_total"], Decimal("7.16"))
        self.assertEqual(closed["realized_gross_pnl"], Decimal("325.00"))
        self.assertEqual(closed["realized_net_pnl"], Decimal("317.84"))

    def test_partial_exit_with_missing_fees_is_counted_in_the_report(self):
        _, rows = read_fixture()
        rows[-1].update(filled_qty="50", amount="515.00", tax="")
        report = self.review_rows(rows)
        # The second signal has no receipts, so it already counts as pending.
        html = render_report(report)
        self.assertIn("部分卖出", html)
        self.assertIn("缺少印花税", html)
        self.assertRegex(html, r"待核对信号</dt>\s*<dd class=\"metric-value\">2</dd>")
        self.assertIn("尚有 50 股未卖出", html)

    def test_conflicting_receipt_id_is_rejected(self):
        _, rows = read_fixture()
        conflict = {**rows[0], "filled_qty": "99"}
        with self.assertRaisesRegex(ValueError, "conflicting repeat"):
            self.review_rows([*rows, conflict])

    def test_receipt_with_wrong_symbol_is_rejected(self):
        _, rows = read_fixture()
        rows[0]["code"] = "999999"
        with self.assertRaisesRegex(ValueError, "invalid signal link"):
            self.review_rows(rows)

    def test_unlinked_receipt_does_not_enter_results(self):
        _, rows = read_fixture()
        rows[-1]["signal_id"] = ""
        report = self.review_rows(rows)
        self.assertEqual(report["unlinked_receipts"], 1)
        self.assertEqual(report["signals"][0]["sample_status"], "ENTRY_FILLED_VERIFIED")
