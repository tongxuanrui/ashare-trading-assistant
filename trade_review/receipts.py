"""Broker receipt parsing and reconciliation extracted from the Tongxin assistant."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal
import json
import re
from typing import Mapping


CN_TZ = timezone(timedelta(hours=8))


NO_EXECUTION_STATUSES = {
    "全部撤单", "全撤", "废单", "拒绝", "已拒绝", "未报", "失效", "REJECTED", "INVALID",
    "拒单", "已拒单", "REJECTED_BY_BROKER",
}
# These may refer to cancellation of just the unfilled remainder.
CANCEL_STATUSES = {"已撤", "撤单", "已撤单", "CANCELED", "CANCELLED", "EXPIRED"}
PARTIAL_STATUSES = {
    "部成", "部分成交", "部撤", "部分撤单", "部成部撤", "部分成交已撤", "部分成交后撤单",
    "PARTIALLY_FILLED", "PARTIALLY_CANCELED", "PARTIALLY_CANCELLED",
}
FILLED_STATUSES = {"已成", "全成", "全部成交", "成交", "已成交", "FILLED", "FULLY_FILLED"}
UNFILLED_STATUSES = {"未成交", "待成交", "已报未成交", "UNFILLED", "NOT_FILLED"}
TERMINAL_NO_FILL_STATUSES = NO_EXECUTION_STATUSES | CANCEL_STATUSES
KNOWN_STATUSES = TERMINAL_NO_FILL_STATUSES | PARTIAL_STATUSES | FILLED_STATUSES | UNFILLED_STATUSES
DECIMAL_TEXT = re.compile(r"[+-]?(?:(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?|\.[0-9]+)")

# Some invisible characters (e.g. variation selectors) pass str.isprintable().
_INVISIBLE_MARKS = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")


def check_identifier(value: str, field: str) -> None:
    """Reject ambiguous IDs, without merging potentially distinct receipts."""
    if not value.isprintable() or _INVISIBLE_MARKS.search(value):
        raise ValueError(f"{field} contains invisible characters")


ALIASES = {
    "record_type": ("record_type", "记录类型", "数据类型"),
    "trade_date": ("trade_date", "成交日期", "委托日期", "业务日期", "日期"),
    "time": ("time", "成交时间", "委托时间", "时间"),
    "code": ("code", "证券代码", "股票代码"),
    "side": ("side", "买卖方向", "操作", "买卖标志", "业务名称"),
    "order_id": ("order_id", "委托编号", "合同编号", "申报编号"),
    "trade_id": ("trade_id", "成交编号", "成交序号"),
    "order_price": ("order_price", "委托价格", "委托价"),
    "order_qty": ("order_qty", "委托数量", "委托股数"),
    "filled_qty": ("filled_qty", "成交数量", "成交股数"),
    "fill_price": ("fill_price", "成交价格", "成交均价", "成交价"),
    "amount": ("amount", "成交金额", "发生金额"),
    "status": ("status", "委托状态", "状态", "备注"),
    "commission": ("commission", "佣金", "手续费"),
    "tax": ("tax", "印花税"),
    "transfer_fee": ("transfer_fee", "过户费"),
    "other_fee": ("other_fee", "其他费用", "规费"),
    "updated_at": ("updated_at", "更新时间", "状态时间", "回报时间"),
}


FEE_FIELDS = ("commission", "tax", "transfer_fee", "other_fee")


@dataclass(frozen=True)
class Receipt:
    kind: str
    trade_date: date
    occurred_at: datetime
    code: str
    side: str
    order_id: str
    trade_id: str
    price: Decimal
    quantity: int
    filled_qty: int
    amount: Decimal
    status: str
    commission: Decimal
    tax: Decimal
    transfer_fee: Decimal
    other_fee: Decimal
    fee_complete: bool
    missing_fee_fields: tuple[str, ...]
    updated_at: datetime | None
    raw: dict[str, str]
    source_line: int | None = field(default=None, compare=False)
    exchange: str | None = None
    declared_order_qty: int | None = None
    declared_order_at: datetime | None = None


def parse_symbol(value: object) -> tuple[str, str | None]:
    match = re.fullmatch(
        r"(?:(SH|SZ|BJ)[. ]?)?([0-9]{6})(?:\.(SH|SZ|BJ)|\.0)?",
        str(value or "").strip().upper(),
    )
    if not match:
        raise ValueError(f"invalid stock code: {value!r}")
    prefix, code, suffix = match.groups()
    if prefix and suffix and prefix != suffix:
        raise ValueError(f"conflicting exchanges in stock code: {value!r}")
    return code, prefix or suffix


def normalize_code(value: object) -> str:
    return parse_symbol(value)[0]


def normalize_side(value: object) -> str:
    text = str(value or "").strip().upper()
    if text in {"BUY", "B", "买", "买入", "证券买入", "融资买入"}:
        return "BUY"
    if text in {"SELL", "S", "卖", "卖出", "证券卖出", "卖券还款"}:
        return "SELL"
    raise ValueError(f"unsupported side: {value!r}")


def parse_date(value: object) -> date:
    text = str(value or "").strip().replace("/", "-")
    if len(text) == 8 and text.isdigit():
        return datetime.strptime(text, "%Y%m%d").date()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    # Excel may export a date cell as an ISO timestamp at midnight.
    if re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:", text):
        return datetime.fromisoformat(text).date()
    raise ValueError(f"invalid trade_date: {value!r}")


def parse_datetime(day: date, value: object) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("receipt time is required")
    if "T" in text or ("-" in text and " " in text):
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    else:
        # Keep separators in place. Removing them turns "1:23:4" into 12:34.
        if re.match(r"^[0-9]:", text):
            text = "0" + text
        if not re.match(r"^[0-9]{2}:?[0-9]{2}", text):
            raise ValueError(f"invalid receipt time: {text!r}")
        clock = time.fromisoformat(text)
        parsed = datetime.combine(day, clock)
    return parsed.replace(tzinfo=CN_TZ) if parsed.tzinfo is None else parsed.astimezone(CN_TZ)


def decimal_value(value: object, *, default: str = "0", name: str = "number", currency: bool = True) -> Decimal:
    text = "" if value is None else str(value).strip()
    if not text:
        return Decimal(default)
    if currency and text.startswith(("¥", "￥")):
        text = text[1:].lstrip()
    # Validate before removing separators. "1,00" must never turn into 100.
    if not DECIMAL_TEXT.fullmatch(text):
        raise ValueError(f"invalid decimal in {name}: {value!r}")
    return Decimal(text.replace(",", ""))


def int_value(value: object, *, default: int = 0) -> int:
    number = decimal_value(value, default=str(default), name="quantity", currency=False)
    if number != number.to_integral_value():
        raise ValueError(f"fractional share quantity: {value!r}")
    return int(number)


def _record_type(value: str) -> str:
    if value.upper() in {"ORDER", "委托"}:
        return "ORDER"
    if value.upper() in {"FILL", "TRADE", "成交"}:
        return "FILL"
    raise ValueError(f"unsupported record_type: {value!r}")


def canonical_row(row: Mapping[str, object]) -> dict[str, str]:
    cleaned = {str(k).strip(): str(v if v is not None else "").strip() for k, v in row.items() if k is not None}
    result: dict[str, str] = {}
    for canonical, names in ALIASES.items():
        values = [cleaned[name] for name in names if cleaned.get(name) and name != "备注"]
        # Free-form remarks are not status evidence unless they contain a known status.
        if canonical == "status" and not values and cleaned.get("备注", "").upper() in KNOWN_STATUSES:
            values = [cleaned["备注"]]
        if not values:
            continue
        if canonical == "record_type":
            values = [_record_type(value) for value in values]
            if len(set(values)) > 1:
                raise ValueError("conflicting values for record_type")
        if canonical == "time":
            # A broker can export the order and its later execution in separate columns.
            is_fill = result.get("record_type") == "FILL" or any(cleaned.get(k) for k in ALIASES["trade_id"])
            other = "委托时间" if is_fill else "成交时间"
            if cleaned.get(other):
                values = [cleaned[name] for name in names if name != other and cleaned.get(name)]
                if not values:
                    raise ValueError("fill time is required" if is_fill else "order time is required")
                day = parse_date(result.get("trade_date"))
                reported, other_time = parse_datetime(day, values[0]), parse_datetime(day, cleaned[other])
                if other_time.date() != day:
                    raise ValueError("receipt date/time mismatch")
                if (is_fill and reported < other_time) or (not is_fill and reported > other_time):
                    raise ValueError("fill time precedes order time")
                if is_fill:
                    result["order_at"] = cleaned[other]
        if len(values) > 1:
            if canonical in {"time", "updated_at"}:
                day = parse_date(result.get("trade_date"))
                if len({parse_datetime(day, value) for value in values}) > 1:
                    raise ValueError(f"conflicting values for {canonical}")
            if canonical in (*FEE_FIELDS, "amount", "order_price", "fill_price") and len({
                decimal_value(value, name=canonical) for value in values
            }) > 1:
                raise ValueError(f"conflicting values for {canonical}")
            if canonical in {"order_qty", "filled_qty"} and len({int_value(value) for value in values}) > 1:
                raise ValueError(f"conflicting values for {canonical}")
            if canonical == "trade_date" and len({parse_date(value) for value in values}) > 1:
                raise ValueError("conflicting values for trade_date")
            if canonical == "code":
                symbols = [parse_symbol(value) for value in values]
                if len({code for code, _ in symbols}) > 1 or len({ex for _, ex in symbols if ex}) > 1:
                    raise ValueError("conflicting values for code")
                # Keep the exchange even when only a secondary column supplies it.
                values = [next((v for v, (_, ex) in zip(values, symbols) if ex), values[0])]
            if canonical == "status":
                states = {value.upper() for value in values}
                if len(states) > 1 and not any(states <= group for group in (
                    FILLED_STATUSES, PARTIAL_STATUSES, CANCEL_STATUSES, NO_EXECUTION_STATUSES, UNFILLED_STATUSES,
                )):
                    raise ValueError("conflicting values for status")
            if canonical == "side" and len({normalize_side(value) for value in values}) > 1:
                raise ValueError("conflicting values for side")
            if canonical in {"order_id", "trade_id"} and len(set(values)) > 1:
                raise ValueError(f"conflicting values for {canonical}")
        result[canonical] = values[0]
    result["_raw"] = json.dumps(cleaned, ensure_ascii=False, sort_keys=True)
    return result


def parse_receipt(row: Mapping[str, object]) -> Receipt:
    item = canonical_row(row)
    day = parse_date(item.get("trade_date"))
    occurred = parse_datetime(day, item.get("time"))
    if occurred.date() != day:
        raise ValueError("receipt date/time mismatch")
    trade_id = item.get("trade_id", "").strip()
    kind = item.get("record_type", "FILL" if trade_id else "ORDER")
    if kind == "ORDER" and trade_id:
        raise ValueError("order receipt cannot include a trade_id")
    side = normalize_side(item.get("side"))
    code, exchange = parse_symbol(item.get("code"))
    order_id = item.get("order_id", "").strip()
    check_identifier(order_id, "order_id")
    check_identifier(trade_id, "trade_id")
    requested = int_value(item["order_qty"]) if "order_qty" in item else None
    if kind == "ORDER":
        if not order_id:
            raise ValueError("order receipt requires order_id/委托编号")
        quantity = requested or 0
        if quantity <= 0:
            raise ValueError("order quantity must be positive")
        price = decimal_value(item.get("order_price"), name="order_price")
        filled_qty = int_value(item.get("filled_qty"))
        amount = Decimal("0")
    else:
        if not trade_id:
            raise ValueError("fill receipt requires trade_id/成交编号")
        quantity = int_value(item.get("filled_qty"))
        if quantity <= 0:
            raise ValueError("fill quantity must be positive")
        filled_qty = quantity
        if requested is not None and filled_qty > requested:
            raise ValueError("filled_qty exceeds reported order_qty")
        price = decimal_value(item.get("fill_price"), name="fill_price")
        if price <= 0:
            raise ValueError("fill price must be positive")
        amount = decimal_value(item.get("amount"), default=str(price * quantity), name="amount")
        if amount <= 0:
            raise ValueError("fill amount must be positive")
    fees = {name: decimal_value(item.get(name), name=name) for name in FEE_FIELDS}
    for name, value in fees.items():
        if value < 0:
            raise ValueError(f"negative fees require manual review ({name})")
    if kind == "ORDER" and not 0 <= filled_qty <= quantity:
        raise ValueError("order filled quantity exceeds order quantity")
    missing = tuple(field for field in FEE_FIELDS if field not in item)
    return Receipt(
        kind=kind, trade_date=day, occurred_at=occurred, code=code, side=side,
        order_id=order_id, trade_id=trade_id, price=price, quantity=quantity,
        filled_qty=filled_qty, amount=amount, status=item.get("status", "UNKNOWN" if kind == "ORDER" else ""),
        declared_order_qty=requested,
        declared_order_at=parse_datetime(day, item["order_at"]) if "order_at" in item else None,
        **fees, fee_complete=not missing, missing_fee_fields=missing,
        updated_at=parse_datetime(day, item["updated_at"]) if item.get("updated_at") else None,
        raw=json.loads(item["_raw"]), exchange=exchange,
    )


def is_terminal_no_fill_status(value: object) -> bool:
    return str(value or "").strip().upper() in TERMINAL_NO_FILL_STATUSES


def _order_key(row: dict) -> tuple:
    return row["broker"], row["account_alias"], row["trade_date"], row.get("broker_order_id")


def _status_conflicts(order: dict) -> bool:
    status = str(order.get("order_status") or "").strip().upper()
    filled, requested = order["filled_qty"], order.get("order_qty")
    if status in NO_EXECUTION_STATUSES or status in UNFILLED_STATUSES:
        return filled != 0
    if requested is None or requested <= 0 or not 0 <= filled <= requested:
        return True
    if status in CANCEL_STATUSES:
        return filled >= requested
    if status in PARTIAL_STATUSES:
        return not 0 < filled < requested
    if status in FILLED_STATUSES:
        return filled != requested
    # Unknown order statuses cannot substantiate an execution, even if the quantities agree.
    return filled > 0


def evaluate_sample(fills: list[dict], orders: list[dict], *, review_lines: set[int] | None = None) -> dict:
    """Account-specific FIFO quantity checks; no price-touch or assumed cost proof."""
    fills = sorted(fills,key=lambda row:(row["filled_at"],row.get("receipt_key","")))
    buys = [row for row in fills if row["side"] == "BUY"]
    sells = [row for row in fills if row["side"] == "SELL"]
    buy_qty = sum(row["fill_qty"] for row in buys)
    sell_qty = sum(row["fill_qty"] for row in sells)
    buy_amount = sum((row["fill_amount"] for row in buys),Decimal(0))
    sell_amount = sum((row["fill_amount"] for row in sells),Decimal(0))
    reasons = set()

    def flag(reason: str, *rows: dict) -> None:
        reasons.add(reason)
        if review_lines is not None:
            review_lines.update(row["source_line"] for row in rows if row.get("source_line"))

    for row in fills + orders:
        if row.get("review_reason"):
            flag(row["review_reason"], row)
    accounts = {(row["broker"],row["account_alias"]) for row in fills+orders}
    if len(accounts)>1:
        flag("MULTIPLE_ACCOUNTS_FOR_PLAN", *fills, *orders)
    orders_by_key = {_order_key(order): order for order in orders}
    order_days = {key[:3] for key in orders_by_key}
    by_order = {}
    lots = []
    for row in fills:
        key = _order_key(row)
        # A fills-only export is supported. If an order snapshot is provided
        # for this account and day, an unmatched fill requires review.
        order = orders_by_key.get(key)
        if key[:3] in order_days and order is None:
            flag("UNMATCHED_FILL_ORDER", row)
        if row.get("broker_order_id"):
            by_order.setdefault(key, []).append(row)
        fill_status = str(row.get("order_status") or "").strip().upper()
        requested = row.get("order_qty") or (order or {}).get("order_qty")
        if requested and fill_status in PARTIAL_STATUSES and row["fill_qty"] == requested:
            flag("ORDER_STATUS_MISMATCH", row)
        if not row.get("broker_order_id") and requested and fill_status in FILLED_STATUSES and row["fill_qty"] != requested:
            flag("ORDER_STATUS_MISMATCH", row)
        if fill_status in CANCEL_STATUSES:
            # A cancelled order may have fills only for a documented partial execution.
            if not order or not 0 < order["filled_qty"] < (order.get("order_qty") or 0):
                flag("ORDER_STATUS_MISMATCH", row)
        elif fill_status and fill_status not in FILLED_STATUSES and fill_status not in PARTIAL_STATUSES:
            # A missing status is normal in a fills-only export. An explicit unknown
            # broker code needs review even when quantities and fees happen to balance.
            flag("ORDER_STATUS_MISMATCH", row)
        if abs(row["fill_amount"]-row["fill_price"]*row["fill_qty"]) > Decimal("0.01"):
            flag("FILL_AMOUNT_PRICE_MISMATCH", row)
        if row["side"] == "BUY":
            lots.append([row["filled_at"].date(),row["fill_qty"]])
            continue
        remaining = row["fill_qty"]
        for lot in lots:
            if lot[0] < row["filled_at"].date():
                used=min(remaining,lot[1]); lot[1]-=used; remaining-=used
        if remaining:
            flag("SELL_BEFORE_BUY_OR_T1_OR_OVERSELL", row)
    for key, linked in by_order.items():
        if len({row["side"] for row in linked}) > 1:
            flag("ORDER_FILL_SIDE_MISMATCH", *linked)
        order = orders_by_key.get(key)
        declared = {row["order_qty"] for row in linked if row.get("order_qty") is not None}
        if order and order.get("order_qty") is not None:
            declared.add(order["order_qty"])
        if declared:
            # Earlier partial executions may precede the final fill. Check a claimed
            # full execution against the entire order, not an individual trade.
            total = sum(row["fill_qty"] for row in linked)
            if len(declared) > 1 or total > min(declared):
                flag("ORDER_FILL_QUANTITY_MISMATCH", *linked, *([order] if order else []))
            elif total < min(declared) and any(
                str(row.get("order_status") or "").strip().upper() in FILLED_STATUSES for row in linked
            ):
                flag("ORDER_STATUS_MISMATCH", *linked, *([order] if order else []))
    for order in orders:
        linked = by_order.get(_order_key(order), [])
        executed = sum(row["fill_qty"] for row in linked)
        # Database records use order_at. The CSV adapter uses filled_at for the
        # event timestamp of both kinds. A later status update is not the order time.
        order_at = order.get("order_at") or order.get("filled_at")
        if order_at:
            early = [row for row in linked if row["filled_at"] < order_at]
            if early:
                flag("ORDER_FILL_TIME_MISMATCH", order, *early)
        if any(row["side"] != order["side"] for row in linked):
            flag("ORDER_FILL_SIDE_MISMATCH", order, *linked)
        if any(row.get("code") != order.get("code") for row in linked):
            flag("ORDER_FILL_CODE_MISMATCH", order, *linked)
        if _status_conflicts(order):
            flag("ORDER_STATUS_MISMATCH", order, *linked)
        if executed != order["filled_qty"]:
            flag("ORDER_FILL_QUANTITY_MISMATCH", order, *linked)
    fee_complete = bool(fills) and all(row["fee_complete"] for row in fills)
    fees = sum((sum((row[field] for field in FEE_FIELDS),Decimal(0)) for row in fills),Decimal(0)) if fee_complete else None
    no_fill = bool(orders) and all(row["side"] == "BUY" and row["filled_qty"] == 0
                                and is_terminal_no_fill_status(row["order_status"]) for row in orders)
    gross = net = ret = None
    if reasons:
        status = "REVIEW_REQUIRED"
    elif buy_qty and sell_qty == buy_qty:
        gross = sell_amount-buy_amount
        if fee_complete:
            net=gross-fees; ret=net/buy_amount*100; status="CLOSED_VERIFIED"
        else:
            status="AWAITING_FEE_RECONCILIATION"
    elif buy_qty and sell_qty:
        status="PARTIAL_EXIT_VERIFIED"
    elif buy_qty:
        status="ENTRY_FILLED_VERIFIED"
    elif no_fill:
        status="ORDER_NO_FILL_VERIFIED"
    else:
        status="WAITING_FOR_RECEIPT"
    return {"sample_status":status,"entry_filled_qty":buy_qty,"exit_filled_qty":sell_qty,
            "entry_avg_price":buy_amount/buy_qty if buy_qty else None,
            "exit_avg_price":sell_amount/sell_qty if sell_qty else None,
            "entry_first_fill_at":buys[0]["filled_at"] if buys else None,
            "entry_last_fill_at":buys[-1]["filled_at"] if buys else None,
            "exit_first_fill_at":sells[0]["filled_at"] if sells else None,
            "exit_last_fill_at":sells[-1]["filled_at"] if sells else None,
            "fees_total":fees,"fee_complete":fee_complete,"realized_gross_pnl":gross,
            "realized_net_pnl":net,"realized_net_return_pct":ret,
            "receipt_evidence":bool(fills or orders),"ambiguity_note":";".join(sorted(reasons)) or None}
