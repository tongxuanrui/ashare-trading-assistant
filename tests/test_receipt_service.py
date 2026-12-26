"""Offline checks for the database-facing adapter. No PostgreSQL or broker access."""

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch
import subprocess
import sys

import pytest

from services import ab_account_reconciliation as accounts
from services import ab_execution_receipt_service as service
from trade_review import receipts
from trade_review.review import as_execution_row


ROOT = Path(__file__).resolve().parents[1]


def test_legacy_imports_use_shared_rules_and_read_broker_csv(tmp_path):
    assert service.parse_receipt is receipts.parse_receipt
    assert service.evaluate_sample is receipts.evaluate_sample
    path = tmp_path / "holdings.csv"
    path.write_text('证券代码,持仓数量,成本价\n000000.SZ,"1,000",￥10.20\n', encoding="gb18030")
    position, = accounts.parse_positions(service.read_rows(path))
    assert (position["code"], position["quantity"], position["cost_price"]) == ("000000", 1000, "10.20")


def test_bad_input_stops_before_database_access(tmp_path):
    path = tmp_path / "fills.csv"
    path.write_text("commission,commission\n1,0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="distinct"):
        service.import_receipt_file(None, path, broker="fixture", account_alias="demo")
    path.write_text("trade_date,time,code,side,trade_id,filled_qty,fill_price,commission\n"
                    "2026-01-06,09:35,000000,BUY,b1,100,10,￥\n", encoding="utf-8")
    with pytest.raises(ValueError, match="commission"):
        service.import_receipt_file(None, path, broker="fixture", account_alias="demo")


def test_archived_fills_recover_status_without_adding_database_columns():
    rows = service.read_rows(ROOT / "examples" / "receipts.csv")
    fills = []
    for raw in rows:
        fill = as_execution_row(service.parse_receipt(raw))
        for field in ("source_line", "order_status", "order_qty", "filled_qty"):
            fill.pop(field)
        fills.append({**fill, "raw_row": raw})

    def evaluate():
        return service.evaluate_sample([service._fill_for_review(row) for row in fills], [])

    result = evaluate()
    assert result["realized_net_pnl"] == Decimal("27.50")
    assert set(result) == {
        "sample_status", "entry_filled_qty", "exit_filled_qty", "entry_avg_price", "exit_avg_price",
        "entry_first_fill_at", "entry_last_fill_at", "exit_first_fill_at", "exit_last_fill_at",
        "fees_total", "fee_complete", "realized_gross_pnl", "realized_net_pnl", "realized_net_return_pct",
        "receipt_evidence", "ambiguity_note",
    }
    rows[0]["委托状态"] = "拒绝"
    rejected = evaluate()
    assert rejected["sample_status"] == "REVIEW_REQUIRED"
    assert rejected["ambiguity_note"] == "ORDER_STATUS_MISMATCH"
    assert rejected["realized_net_pnl"] is None
    rows[0].pop("委托状态")
    rows[0]["commission"] = "￥"
    invalid = evaluate()
    assert invalid["sample_status"] == "REVIEW_REQUIRED"
    assert invalid["fees_total"] is invalid["realized_net_pnl"] is None
    rows[0]["commission"] = ""
    assert evaluate()["sample_status"] == "AWAITING_FEE_RECONCILIATION"
    fills[0]["raw_row"] = None
    assert evaluate()["sample_status"] == "REVIEW_REQUIRED"


def test_receipt_entry_points_load_without_optional_integrations(tmp_path):
    for cwd, args in (
        (tmp_path, ["-I", str(ROOT / "services" / "ab_execution_receipt_service.py")]),
        (ROOT, ["-m", "services.ab_execution_receipt_service"]),
        (ROOT, ["-m", "services.ab_account_reconciliation"]),
    ):
        cli = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", *args, "--help"],
            cwd=cwd, capture_output=True, timeout=15, check=True,
        )
        assert b"--status" in cli.stdout


def test_archived_fills_check_aggregate_order_quantity_without_schema_changes():
    buy, sell = service.read_rows(ROOT / "examples" / "receipts.csv")
    first = dict(buy, order_qty="100", filled_qty="60", amount="600")
    second = dict(first, trade_id="b2")
    rows = []
    for raw in (first, second, dict(sell, filled_qty="120", amount="1236")):
        fill = as_execution_row(service.parse_receipt(raw))
        fill.pop("order_qty")
        rows.append(service._fill_for_review({**fill, "raw_row": raw}))
    result = service.evaluate_sample(rows, [])
    assert result["sample_status"] == "REVIEW_REQUIRED"
    assert result["ambiguity_note"] == "ORDER_FILL_QUANTITY_MISMATCH"
    assert result["realized_net_pnl"] is None


@pytest.mark.parametrize(("previous", "incoming", "event"), [
    ({}, {"status": "REJECTED_BY_BROKER"}, "CONFLICT"),
    ({"commission": "", "status": "拒单"}, {}, "CONFLICT"),
    ({"order_qty": "100"}, {"order_qty": "200"}, "CONFLICT"),
    ({"委托时间": "09:31"}, {"委托时间": "09:32"}, "CONFLICT"),
    ({"commission": ""}, {}, "FEE_COMPLETED"),
    ({"status": "FILLED"}, {"status": "已成"}, "DUPLICATE"),
    ({}, {"order_qty": "200"}, "FILL_EVIDENCE_UPDATE"),
    ({"status": "部分成交", "order_qty": "200", "updated_at": "09:36"},
     {"status": "已成", "order_qty": "200", "updated_at": "09:37"}, "FILL_EVIDENCE_UPDATE"),
    ({"status": "部分成交", "order_qty": "200", "updated_at": "09:37"},
     {"status": "已成", "order_qty": "200", "updated_at": "09:36"}, "CONFLICT"),
])
def test_reimport_preserves_order_evidence_without_changing_database_schema(previous, incoming, event):
    buy, _ = service.read_rows(ROOT / "examples" / "receipts.csv")
    raw = {**buy, **previous}
    original = service.parse_receipt(raw)
    old = {**as_execution_row(original), "raw_row": raw, "review_reason": None,
           "missing_fee_fields": original.missing_fee_fields}
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = None
    with patch.object(service, "read_rows", return_value=[{**buy, **incoming}]), \
            patch.object(service, "_rows", return_value=[old]), patch.object(service, "_event") as log:
        result = service.import_receipt_file(conn, ROOT / "examples" / "receipts.csv",
                                             broker="fixture", account_alias="demo")
    assert log.call_args.args[3] == event
    counter = {"CONFLICT": "conflicts", "DUPLICATE": "duplicates"}.get(event, "updates")
    assert result[counter] == 1
    if event == "CONFLICT":
        assert "review_reason" in cursor.execute.call_args.args[0]
        assert cursor.execute.call_args.args[1][0] == "FILL_REVISION_CONFLICT"


def test_reconcile_rechecks_order_time_of_previously_matched_fill():
    buy, sell = service.read_rows(ROOT / "examples" / "receipts.csv")
    buy["委托时间"] = "09:20"
    fills = [{**as_execution_row(service.parse_receipt(raw)), "raw_row": raw}
             for raw in (buy, sell)]
    sent_at = fills[0]["filled_at"].replace(minute=30)
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [("demo", sent_at)]
    with patch.object(service, "_rows", side_effect=[[], [], [], fills, []]):
        service.reconcile(conn)
    statement, values = cursor.execute.call_args.args
    assert "UPDATE ab_forward_samples" in statement
    assert "REVIEW_REQUIRED" in values and "INVALID_FILL_RECEIPT" in values
    assert Decimal("27.50") not in values
