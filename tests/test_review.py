import csv
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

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
