"""Regression checks for broker CSV values, order links and report totals."""

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from ashare_assistant.report import render_report
from trade_review.receipts import evaluate_sample, parse_receipt
from trade_review.review import as_execution_row, build_report


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def receipts():
    with (EXAMPLES / "receipts.csv").open(encoding="utf-8", newline="") as stream:
        buy, sell = csv.DictReader(stream)
    order = {
        **buy, "record_type": "ORDER", "time": "09:31:00", "order_qty": "100",
        "trade_id": "", "status": "已成", "order_price": "10",
    }
    return buy, sell, order


@pytest.fixture
def review(tmp_path):
    def run(*rows):
        path = tmp_path / "receipts.csv"
        fields = list(dict.fromkeys(key for row in rows for key in row))
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fields)
            writer.writeheader()
            writer.writerows(rows)
        return build_report(EXAMPLES / "signals.csv", path)

    return run


@pytest.mark.parametrize("bad", ["￥", "¥", ",", "1,00", "1,,000", "1￥5", "1_00", "NaN", "Inf", "-1"])
def test_bad_commission_names_original_line_and_column(review, receipts, bad):
    buy, sell, _ = receipts
    # The quoted note occupies a second physical line, followed by an empty record.
    with pytest.raises(ValueError, match=r"receipts\.csv: record 5: .*commission"):
        review(dict(buy, note="first\nsecond"), {}, dict(sell, commission=bad))


def test_formatted_money_and_zero_are_preserved(review, receipts):
    buy, sell, _ = receipts
    first = review(dict(buy, amount="￥ 1,000.00", commission="¥0"),
                   dict(sell, amount="1,030.00", commission="0.00"))["signals"][0]
    assert first["sample_status"] == "CLOSED_VERIFIED"
    assert first["fees_total"] == Decimal("0.50")
    assert first["realized_net_pnl"] == Decimal("29.50")
    assert first["review_lines"] == []


@pytest.mark.parametrize("column", ["trade_id", "order_id", "signal_id"])
@pytest.mark.parametrize("mark", ["\u200b", "\ufeff", "\ufe0f", "\u202e"])
def test_invisible_ids_cannot_double_verified_profit(review, receipts, column, mark):
    buy, sell, _ = receipts

    def altered(row):
        value = row[column]
        return {**row, column: value[:2] + mark + value[2:]}

    with pytest.raises(ValueError, match=f"record 4: {column} contains invisible"):
        review(buy, sell, altered(buy), altered(sell))


def test_signal_file_rejects_invisible_identifier(tmp_path):
    signals = tmp_path / "signals.csv"
    csv_text = (EXAMPLES / "signals.csv").read_text(encoding="utf-8")
    signals.write_text(csv_text.replace("demo-closed", "demo-\u200bclosed"), encoding="utf-8")
    with pytest.raises(ValueError, match="record 2: signal_id contains invisible"):
        build_report(signals, EXAMPLES / "receipts.csv")


@pytest.mark.parametrize("value", ["1:23:4", "1:945", "12:3456", "123:456", "10"])
def test_bad_clock_separators_cannot_shift_a_fill_past_the_signal(review, receipts, value):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match="record 2"):
        review(dict(buy, time=value), sell)


@pytest.mark.parametrize("value", ["9:35", "09:35", "0935", "093500", "09:35:00.500"])
def test_broker_time_formats_keep_their_meaning(review, receipts, value):
    buy, sell, _ = receipts
    row = review(dict(buy, time=value), sell)["signals"][0]
    assert row["realized_net_pnl"] == Decimal("27.50")


def test_conflicting_fee_aliases_are_not_silently_ignored(review, receipts):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match="record 2: conflicting values for commission"):
        review(dict(buy, 佣金="2.00"), sell)
    assert review(dict(buy, 佣金="1.00"), sell)["signals"][0]["fees_total"] == Decimal("2.50")


@pytest.mark.parametrize(("fields", "name"), [
    ({"成交数量": "500"}, "filled_qty"), ({"成交金额": "5000.00"}, "amount"),
    ({"证券代码": "000001"}, "code"), ({"成交价格": "10.20"}, "fill_price"),
    ({"成交日期": "2026-01-07"}, "trade_date"), ({"trade_date": "2026-01-06bad"}, "trade_date"),
    ({"status": "已成", "委托状态": "拒绝"}, "status"),
])
def test_mixed_export_rejects_conflicting_columns_and_invalid_dates(review, receipts, fields, name):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match=f"record 2: .*{name}"):
        review({**buy, **fields}, sell)


def test_equivalent_export_fields_keep_the_most_specific_symbol(review, receipts):
    buy, sell, _ = receipts
    buy.update(成交数量="100.0", 成交金额="1,000.00", 证券代码="000000.SZ",
               成交日期="20260106", status="FILLED", 委托状态="已成", 备注="柜台导出")
    assert review(buy, sell)["signals"][0]["realized_net_pnl"] == Decimal("27.50")
    with pytest.raises(ValueError, match="conflicting exchanges"):
        review(buy, dict(sell, code="000000.SH"))


def test_missing_fee_does_not_become_zero_or_enter_report_total(review, receipts):
    buy, sell, _ = receipts
    report = review(buy, {}, dict(sell, tax=" "))
    row = report["signals"][0]
    assert row["sample_status"] == "AWAITING_FEE_RECONCILIATION"
    assert row["review_lines"] == [4]
    assert row["fees_total"] is row["realized_net_pnl"] is None
    html = render_report(report)
    assert "缺少印花税" in html and "回执 CSV 第 4 行" in html
    assert "0 条成交与费用已核实" in html


@pytest.mark.parametrize("change,reason", [
    (dict(side="SELL"), "ORDER_FILL_SIDE_MISMATCH"),
    (dict(status="拒绝"), "ORDER_STATUS_MISMATCH"),
    (dict(status="未成交"), "ORDER_STATUS_MISMATCH"),
    (dict(status="未识别的状态"), "ORDER_STATUS_MISMATCH"),
    (dict(status="REJECTED"), "ORDER_STATUS_MISMATCH"),
    (dict(status="全部撤单"), "ORDER_STATUS_MISMATCH"),
    (dict(status="CANCELLED"), "ORDER_STATUS_MISMATCH"),
    (dict(order_qty="200"), "ORDER_STATUS_MISMATCH"),
    (dict(status="部撤", filled_qty="50"), "ORDER_FILL_QUANTITY_MISMATCH"),
])
def test_conflicts_cannot_be_reported_as_verified(review, receipts, change, reason):
    buy, sell, order = receipts
    report = review(buy, sell, dict(order, **change))
    first = report["signals"][0]
    assert first["sample_status"] == "REVIEW_REQUIRED"
    assert reason in first["ambiguity_note"]
    assert first["review_lines"] == [2, 4]
    assert first["realized_net_pnl"] is None
    html = render_report(report)
    assert "回执 CSV 第 2、4 行" in html
    assert "0 条成交与费用已核实" in html and "+27.50" not in html


@pytest.mark.parametrize("status", ["部撤", "部分成交已撤", "CANCELED", "已撤"])
def test_partial_cancellation_matches_split_fills_without_counting_order_fees(review, receipts, status):
    buy, sell, order = receipts
    first = dict(buy, filled_qty="30", amount="300", commission="0.30")
    second = dict(buy, filled_qty="70", amount="700", commission="0.70", trade_id="fill-b2")
    report = review(sell, first, dict(order, order_qty="300", status=status), second, first)
    row = report["signals"][0]
    assert report["duplicate_receipts"] == 1
    assert row["sample_status"] == "CLOSED_VERIFIED"
    assert row["realized_net_pnl"] == Decimal("27.50")


def test_cancel_status_on_a_fill_needs_a_partial_order(review, receipts):
    buy, sell, order = receipts
    buy["status"] = "已撤"
    assert review(buy, sell)["signals"][0]["sample_status"] == "REVIEW_REQUIRED"
    row = review(buy, sell, dict(order, status="已撤", order_qty="300"))["signals"][0]
    assert row["sample_status"] == "CLOSED_VERIFIED"


def test_different_exchanges_do_not_collapse_into_one_symbol(review, receipts):
    buy, sell, _ = receipts
    buy["code"] = "SH000000"
    with pytest.raises(ValueError, match="record 3: conflicting exchanges"):
        review(buy, dict(sell, code="000000.SZ"))
    assert review(buy, dict(sell, code="000000.SH"))["signals"][0]["sample_status"] == "CLOSED_VERIFIED"


def test_ambiguous_side_or_order_aliases_are_rejected(review, receipts):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match="record 2: conflicting values for side"):
        review(dict(buy, 买卖方向="卖出"), sell)
    with pytest.raises(ValueError, match="record 2: conflicting values for order_id"):
        review(dict(buy, 委托编号="other"), sell)
    assert review(dict(buy, 买卖方向="买入"), sell)["signals"][0]["sample_status"] == "CLOSED_VERIFIED"


def test_cancelled_unfilled_order_and_unrelated_fill_are_different(review, receipts):
    buy, sell, order = receipts
    cancelled = dict(order, status="已撤", filled_qty="0")
    assert review(cancelled)["signals"][0]["sample_status"] == "ORDER_NO_FILL_VERIFIED"
    row = review(dict(buy, order_id="other"), sell, cancelled)["signals"][0]
    assert row["sample_status"] == "REVIEW_REQUIRED"
    assert "UNMATCHED_FILL_ORDER" in row["ambiguity_note"]
    assert row["review_lines"] == [2]


def test_order_links_cannot_cross_signals_or_hide_missing_header(review, receipts):
    buy, sell, order = receipts
    with pytest.raises(ValueError, match="records 2 and 4: conflicting signal links"):
        review(buy, sell, dict(order, signal_id="demo-waiting"))
    with pytest.raises(ValueError, match="missing receipt column signal_id"):
        review({key: value for key, value in buy.items() if key != "signal_id"})
    with pytest.raises(ValueError, match="cannot include a trade_id"):
        review(dict(order, trade_id="fill-b1"))


@pytest.mark.parametrize("field", ["broker", "account_alias"])
def test_account_columns_must_be_consistent_even_if_partly_blank(review, receipts, field):
    buy, sell, _ = receipts
    for value in ["B", ""]:
        with pytest.raises(ValueError, match="record 3: split receipts"):
            review({**buy, field: "A"}, {**sell, field: value})


def test_database_rows_need_no_source_line_and_keep_the_database_schema(receipts):
    buy, sell, order = [as_execution_row(parse_receipt(row)) for row in receipts]
    for row in (buy, sell, order):
        del row["source_line"]
    for row in (buy, sell):
        del row["order_status"]
    result = evaluate_sample([buy, sell], [order])
    assert "review_lines" not in result
    assert result["sample_status"] == "CLOSED_VERIFIED"
    order["side"] = "SELL"
    assert evaluate_sample([buy, sell], [order])["sample_status"] == "REVIEW_REQUIRED"


@pytest.mark.parametrize(("fields", "field"), [
    ({"成交时间": "09:25:00"}, "time"),
    ({"记录类型": "委托"}, "record_type"),
    ({"updated_at": "09:39", "回报时间": "09:40"}, "updated_at"),
])
def test_conflicting_export_times_or_kinds_stop_import(review, receipts, fields, field):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match=f"record 2: conflicting values for {field}"):
        review({**buy, **fields}, sell)


def test_execution_time_order_time_and_last_update_are_distinct(review, receipts):
    buy, sell, order = receipts
    buy.update(成交时间="093500", 委托时间="09:31", 记录类型="成交", 数据类型="trade",
               备注="柜台导出", updated_at="09:40:00", 回报时间="2026-01-06T01:40:00Z")
    order.update(委托时间="09:31", 成交时间="09:35", 更新时间="10:32")
    assert review(buy, sell, order)["signals"][0]["sample_status"] == "CLOSED_VERIFIED"
    with pytest.raises(ValueError, match="record 2: fill time precedes order time"):
        review(dict(buy, 委托时间="09:40"), sell)


@pytest.mark.parametrize("status", ["REJECTED_BY_BROKER", "拒单", "UNKNOWN", "未识别的回报"])
def test_explicit_unrecognized_or_rejected_fill_status_is_not_missing(review, receipts, status):
    buy, sell, _ = receipts
    row = review(dict(buy, status=status), sell)["signals"][0]
    assert row["sample_status"] == "REVIEW_REQUIRED"
    assert row["ambiguity_note"] == "ORDER_STATUS_MISMATCH"
    assert row["review_lines"] == [2]
    assert row["realized_net_pnl"] is None
    assert review(dict(buy, status=" "), sell)["signals"][0]["sample_status"] == "CLOSED_VERIFIED"


def test_execution_before_order_needs_review_even_if_export_rows_are_shuffled(review, receipts):
    buy, sell, order = receipts
    row = review(sell, dict(order, time="10:32"), buy)["signals"][0]
    assert row["sample_status"] == "REVIEW_REQUIRED"
    assert row["ambiguity_note"] == "ORDER_FILL_TIME_MISMATCH"
    assert row["review_lines"] == [3, 4]
    assert row["realized_net_pnl"] is None
    assert review(buy, sell, dict(order, time=buy["time"]))["signals"][0]["sample_status"] == "CLOSED_VERIFIED"


def test_order_at_in_database_is_not_status_update_at(receipts):
    buy, sell, order = [as_execution_row(parse_receipt(row)) for row in receipts]
    order["order_at"] = order.pop("filled_at")
    order["status_updated_at"] = sell["filled_at"]
    assert evaluate_sample([buy, sell], [order])["sample_status"] == "CLOSED_VERIFIED"
    order["order_at"] = buy["filled_at"].replace(hour=10)
    assert evaluate_sample([buy, sell], [order])["ambiguity_note"] == "ORDER_FILL_TIME_MISMATCH"


def test_fill_alone_cannot_exceed_declared_order_quantity(review, receipts):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match="record 2: filled_qty exceeds reported order_qty"):
        review(dict(buy, order_qty="50"), sell)
    assert review(dict(buy, 委托数量="100"), sell)["signals"][0]["sample_status"] == "CLOSED_VERIFIED"


def test_split_fills_respect_the_same_order_limit_after_deduplication(review, receipts):
    buy, sell, order = receipts
    first = dict(buy, order_qty="100", filled_qty="60", amount="600", commission="0.60")
    second = dict(first, trade_id="b2")
    exit_fill = dict(sell, filled_qty="120", amount="1236")
    row = review(second, first, exit_fill)["signals"][0]
    assert row["sample_status"] == "REVIEW_REQUIRED"
    assert row["ambiguity_note"] == "ORDER_FILL_QUANTITY_MISMATCH"
    assert row["review_lines"] == [2, 3] and row["realized_net_pnl"] is None
    second.update(filled_qty="40", amount="400", commission="0.40")
    assert review(second, first, first, sell)["signals"][0]["sample_status"] == "CLOSED_VERIFIED"
    mismatch = review(second, first, sell, dict(order, order_qty="200", status="部撤"))["signals"][0]
    assert mismatch["review_lines"] == [2, 3, 5]
    assert mismatch["ambiguity_note"] == "ORDER_FILL_QUANTITY_MISMATCH"


@pytest.mark.parametrize(("fields", "error"), [
    ({"委托时间": "09:20", "成交时间": "09:35"}, "invalid signal link"),
    ({"委托时间": "2026-01-05T09:31:00+08:00"}, "receipt date/time mismatch"),
    ({"委托时间": "09:31", "time": ""}, "fill time is required"),
])
def test_mixed_fill_cannot_hide_an_early_order_or_missing_execution_time(review, receipts, fields, error):
    buy, sell, _ = receipts
    with pytest.raises(ValueError, match=f"record 2.*{error}"):
        review({**buy, **fields}, sell)


@pytest.mark.parametrize(("quantity", "status"), [(100, "部分成交"), (200, "FULLY_FILLED")])
def test_fill_status_must_match_declared_order_size(review, receipts, quantity, status):
    buy, sell, _ = receipts
    row = review(dict(buy, order_qty=quantity, status=status), sell)["signals"][0]
    assert row["sample_status"] == "REVIEW_REQUIRED"
    assert row["ambiguity_note"] == "ORDER_STATUS_MISMATCH"
    assert row["review_lines"] == [2] and row["realized_net_pnl"] is None


def test_full_status_checks_whole_order_after_deduplicating_partial_fills(review, receipts):
    buy, sell, _ = receipts
    first = dict(buy, order_qty=100, filled_qty=60, amount=600, commission="0.60", status="部分成交")
    last = dict(buy, order_qty=100, filled_qty=40, amount=400, commission="0.40",
                trade_id="b2", time="09:36", status="已成")
    row = review(last, first, last, sell)["signals"][0]
    assert row["sample_status"] == "CLOSED_VERIFIED"
    assert row["realized_net_pnl"] == Decimal("27.50")
