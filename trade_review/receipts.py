"""Broker receipt parsing and reconciliation extracted from the Tongxin assistant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal, InvalidOperation
import json
import re
from typing import Mapping


CN_TZ = timezone(timedelta(hours=8))


TERMINAL_NO_FILL_STATUSES = {
    "已撤", "全部撤单", "已撤单", "废单", "拒绝", "已拒绝", "未报", "失效",
    "CANCELED", "CANCELLED", "REJECTED", "EXPIRED",
}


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


def normalize_code(value: object) -> str:
    match = re.fullmatch(r"(?:(?:SH|SZ|BJ)[. ]?)?(\d{6})(?:\.(?:SH|SZ|BJ)|\.0)?",str(value or "").strip().upper())
    if not match:
        raise ValueError(f"invalid stock code: {value!r}")
    return match.group(1)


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
    return date.fromisoformat(text[:10])


def parse_datetime(day: date, value: object) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("receipt time is required")
    if "T" in text or ("-" in text and " " in text):
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    else:
        compact = text.replace(":", "")
        if compact.isdigit() and len(compact) in {4, 6}:
            fmt = "%H%M" if len(compact) == 4 else "%H%M%S"
            clock = datetime.strptime(compact, fmt).time()
        else:
            clock = time.fromisoformat(text)
        parsed = datetime.combine(day, clock)
    return parsed.replace(tzinfo=CN_TZ) if parsed.tzinfo is None else parsed.astimezone(CN_TZ)


def decimal_value(value: object, *, default: str = "0") -> Decimal:
    text = str(value or "").strip().replace(",", "").replace("¥", "").replace("￥", "")
    try:
        result = Decimal(text or default)
        if not result.is_finite():
            raise ValueError(f"non-finite decimal: {value!r}")
        return result
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal: {value!r}") from exc


def int_value(value: object, *, default: int = 0) -> int:
    number = decimal_value(value, default=str(default))
    if number != number.to_integral_value():
        raise ValueError(f"fractional share quantity: {value!r}")
    return int(number)


def canonical_row(row: Mapping[str, object]) -> dict[str, str]:
    cleaned = {str(k).strip(): str(v if v is not None else "").strip() for k, v in row.items() if k is not None}
    result: dict[str, str] = {}
    for canonical, names in ALIASES.items():
        for name in names:
            if name in cleaned and cleaned[name] != "":
                result[canonical] = cleaned[name]
                break
    result["_raw"] = json.dumps(cleaned, ensure_ascii=False, sort_keys=True)
    return result


def parse_receipt(row: Mapping[str, object]) -> Receipt:
    item = canonical_row(row)
    day = parse_date(item.get("trade_date"))
    occurred = parse_datetime(day, item.get("time"))
    if occurred.date() != day:
        raise ValueError("receipt date/time mismatch")
    trade_id = item.get("trade_id", "").strip()
    explicit = item.get("record_type", "").strip().upper()
    kind = "FILL" if trade_id or explicit in {"FILL", "TRADE", "成交"} else "ORDER"
    side = normalize_side(item.get("side"))
    code = normalize_code(item.get("code"))
    order_id = item.get("order_id", "").strip()
    if kind == "ORDER":
        if not order_id:
            raise ValueError("order receipt requires order_id/委托编号")
        quantity = int_value(item.get("order_qty"))
        if quantity <= 0:
            raise ValueError("order quantity must be positive")
        price = decimal_value(item.get("order_price"))
        filled_qty = int_value(item.get("filled_qty"))
        amount = Decimal("0")
    else:
        if not trade_id:
            raise ValueError("fill receipt requires trade_id/成交编号")
        quantity = int_value(item.get("filled_qty"))
        if quantity <= 0:
            raise ValueError("fill quantity must be positive")
        filled_qty = quantity
        price = decimal_value(item.get("fill_price"))
        if price <= 0:
            raise ValueError("fill price must be positive")
        amount = decimal_value(item.get("amount"), default=str(price * quantity))
        if amount <= 0:
            raise ValueError("fill amount must be positive")
    fees = {field: decimal_value(item.get(field)) for field in FEE_FIELDS}
    if any(value < 0 for value in fees.values()):
        raise ValueError("negative fees require manual review")
    if kind == "ORDER" and not 0 <= filled_qty <= quantity:
        raise ValueError("order filled quantity exceeds order quantity")
    missing = tuple(field for field in FEE_FIELDS if field not in item)
    return Receipt(
        kind=kind, trade_date=day, occurred_at=occurred, code=code, side=side,
        order_id=order_id, trade_id=trade_id, price=price, quantity=quantity,
        filled_qty=filled_qty, amount=amount, status=item.get("status", "UNKNOWN") or "UNKNOWN",
        **fees, fee_complete=not missing, missing_fee_fields=missing,
        updated_at=parse_datetime(day, item["updated_at"]) if item.get("updated_at") else None,
        raw=json.loads(item["_raw"]),
    )


def is_terminal_no_fill_status(value: object) -> bool:
    return str(value or "").strip().upper() in TERMINAL_NO_FILL_STATUSES


def evaluate_sample(fills: list[dict], orders: list[dict]) -> dict:
    """Account-specific FIFO quantity checks; no price-touch or assumed cost proof."""
    fills = sorted(fills,key=lambda row:(row["filled_at"],row.get("receipt_key","")))
    buys = [row for row in fills if row["side"] == "BUY"]
    sells = [row for row in fills if row["side"] == "SELL"]
    buy_qty = sum(row["fill_qty"] for row in buys)
    sell_qty = sum(row["fill_qty"] for row in sells)
    buy_amount = sum((row["fill_amount"] for row in buys),Decimal(0))
    sell_amount = sum((row["fill_amount"] for row in sells),Decimal(0))
    reasons = [row["review_reason"] for row in fills+orders if row.get("review_reason")]
    accounts = {(row["broker"],row["account_alias"]) for row in fills+orders}
    if len(accounts)>1:
        reasons.append("MULTIPLE_ACCOUNTS_FOR_PLAN")
    lots = []
    for row in fills:
        if abs(row["fill_amount"]-row["fill_price"]*row["fill_qty"]) > Decimal("0.01"):
            reasons.append("FILL_AMOUNT_PRICE_MISMATCH")
        if row["side"] == "BUY":
            lots.append([row["filled_at"].date(),row["fill_qty"]])
            continue
        remaining = row["fill_qty"]
        for lot in lots:
            if lot[0] < row["filled_at"].date():
                used=min(remaining,lot[1]); lot[1]-=used; remaining-=used
        if remaining:
            reasons.append("SELL_BEFORE_BUY_OR_T1_OR_OVERSELL")
    for order in orders:
        executed = sum(row["fill_qty"] for row in fills if row.get("broker_order_id") == order["broker_order_id"]
                       and row["trade_date"] == order["trade_date"] and row["broker"] == order["broker"]
                       and row["account_alias"] == order["account_alias"])
        if executed != order["filled_qty"]:
            reasons.append("ORDER_FILL_QUANTITY_MISMATCH")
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
            "receipt_evidence":bool(fills or orders),"ambiguity_note":";".join(sorted(set(reasons))) or None}
