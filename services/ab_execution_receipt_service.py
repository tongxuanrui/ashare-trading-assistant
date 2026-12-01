# -*- coding: utf-8 -*-
"""Read-only broker receipt intake for the forward 珍宝岛 AB SHADOW loop.

This service never submits broker orders and never updates production holdings.
It imports broker-exported order/fill files, preserves their hashes/raw rows,
and links only unambiguous receipts to already-sent execution plans.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import date, datetime, time, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Mapping

CN_TZ = timezone(timedelta(hours=8))
TARGET_SAMPLE_COUNT = 30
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


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def read_rows(path: Path) -> list[dict[str, object]]:
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError("openpyxl is required for Excel broker exports") from exc
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = book.active
            rows = sheet.iter_rows(values_only=True)
            header = [str(v or "").strip() for v in next(rows)]
            return [dict(zip(header, values)) for values in rows if any(v not in (None, "") for v in values)]
        finally:
            book.close()
    if suffix != ".csv":
        raise ValueError(f"unsupported receipt file: {path.name}")
    data = path.read_bytes()
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
            return list(csv.DictReader(text.splitlines()))
        except UnicodeDecodeError as exc:
            last_error = exc
    raise ValueError(f"cannot decode {path.name}: {last_error}")


def receipt_key(receipt: Receipt, broker: str, account_alias: str) -> str:
    external = receipt.trade_id if receipt.kind == "FILL" else receipt.order_id
    raw = f"{broker}|{account_alias}|{receipt.kind}|{receipt.trade_date}|{external}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_terminal_no_fill_status(value: object) -> bool:
    return str(value or "").strip().upper() in TERMINAL_NO_FILL_STATUSES


def load_sent_plans(workspace: Path) -> list[dict]:
    root = workspace / "queue" / "notifications" / "sent"
    plans = []
    for path in sorted(root.glob("**/*.json")):
        try:
            raw = path.read_bytes()
            item = json.loads(raw.decode("utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if item.get("source") != "core_pool_opportunity_monitor":
            continue
        if item.get("event_type") != "entry_execution_plan" or item.get("outcome") != "sent":
            continue
        meta = item.get("metadata") or {}
        low, high = meta.get("entry_low"), meta.get("entry_high")
        if not meta.get("execution_ready") or low is None or high is None:
            continue
        sent_at = datetime.fromisoformat(str(item.get("finished_at") or item["created_at"]))
        plans.append({
            "plan_key": item["dedup_key"], "notification_id": item["id"],
            "plan_date": sent_at.date(), "code": normalize_code(meta["code"]), "sent_at": sent_at,
            "entry_low": Decimal(str(low)), "entry_high": Decimal(str(high)),
            "hard_stop": meta.get("hard_stop"), "first_target": meta.get("first_target"),
            "score": meta.get("score"), "candidate_rank": meta.get("candidate_rank"),
            "metadata": meta, "source_file": str(path),
            "source_sha256": hashlib.sha256(raw).hexdigest(),
        })
    unique = {p["plan_key"]: p for p in plans}
    return [unique[key] for key in sorted(unique)]


def install_schema(conn, schema_path: Path) -> None:
    with atomic(conn),conn.cursor() as cur:
        cur.execute(schema_path.read_text(encoding="utf-8"))


def sync_plans(conn, workspace: Path) -> int:
    count = 0
    with atomic(conn),conn.cursor() as cur:
        cur.execute("SELECT activated_at FROM ab_execution_loop_state WHERE singleton=1")
        activated_at = cur.fetchone()[0]
        for plan in load_sent_plans(workspace):
            cohort = "PROSPECTIVE" if plan["sent_at"] >= activated_at else "HISTORICAL_RECOVERY"
            cur.execute(
                "SELECT signal_date FROM ab_daily_candidates WHERE code=%s AND signal_date<%s ORDER BY signal_date DESC LIMIT 1",
                (plan["code"], plan["plan_date"]),
            )
            row = cur.fetchone()
            signal_date = row[0] if row else None
            cur.execute(
                """INSERT INTO ab_execution_plans(
                    plan_key,notification_id,cohort,signal_date,plan_date,code,sent_at,entry_low,entry_high,
                    hard_stop,first_target,score,candidate_rank,metadata,source_file,source_sha256)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
                   ON CONFLICT(plan_key) DO NOTHING""",
                (plan["plan_key"], plan["notification_id"], cohort, signal_date, plan["plan_date"], plan["code"],
                 plan["sent_at"], plan["entry_low"], plan["entry_high"], plan["hard_stop"],
                 plan["first_target"], plan["score"], plan["candidate_rank"],
                 json.dumps(plan["metadata"], ensure_ascii=False), plan["source_file"], plan["source_sha256"]),
            )
            count += cur.rowcount
            cur.execute(
                "INSERT INTO ab_forward_samples(plan_key) VALUES(%s) ON CONFLICT(plan_key) DO NOTHING",
                (plan["plan_key"],),
            )
    return count


@contextmanager
def atomic(conn):
    """Works with the project's pooled autocommit connections as well as tests."""
    previous = conn.autocommit
    if previous:
        conn.autocommit = False
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if previous:
            conn.autocommit = True


def _rows(cur) -> list[dict]:
    names = [column[0] for column in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def _event(cur, key, digest, kind, old, new, reason=None):
    cur.execute(
        """INSERT INTO ab_broker_receipt_events
           (receipt_key,file_sha256,event_kind,old_row,new_row,reason)
           VALUES(%s,%s,%s,%s::jsonb,%s::jsonb,%s)""",
        (key,digest,kind,json.dumps(old,default=str) if old else None,
         json.dumps(new,ensure_ascii=False,default=str),reason),
    )


def import_receipt_file(conn, path: Path, *, broker: str, account_alias: str) -> dict:
    digest = file_sha256(path)
    parsed = [parse_receipt(row) for row in read_rows(path)]
    conflicts = updates = duplicates = 0
    with atomic(conn), conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ab_receipt_import'))")
        cur.execute("SELECT broker,account_alias,row_count FROM ab_broker_receipt_files WHERE file_sha256=%s", (digest,))
        existing = cur.fetchone()
        if existing:
            if existing[:2] != (broker,account_alias):
                raise ValueError("same file was imported for a different account; review provenance")
            return {"status": "already_imported", "rows": existing[2], "sha256": digest}
        cur.execute(
            """INSERT INTO ab_broker_receipt_files
               (file_sha256,source_file,broker,account_alias,row_count,import_status)
               VALUES(%s,%s,%s,%s,%s,'IMPORTED')""",
            (digest, str(path), broker, account_alias, len(parsed)),
        )
        for receipt in parsed:
            key = receipt_key(receipt, broker, account_alias)
            raw_json = json.dumps(receipt.raw, ensure_ascii=False)
            table = "ab_broker_orders" if receipt.kind == "ORDER" else "ab_broker_fills"
            cur.execute(f"SELECT * FROM {table} WHERE receipt_key=%s FOR UPDATE", (key,))
            prior = _rows(cur)
            if prior:
                old = prior[0]
                common_changed = old["code"] != receipt.code or old["side"] != receipt.side
                if receipt.kind == "ORDER":
                    changed = common_changed or old["order_qty"] != receipt.quantity or old["order_price"] != (receipt.price or None) or old["order_at"] != receipt.occurred_at
                    same = old["filled_qty"] == receipt.filled_qty and old["order_status"] == receipt.status
                    ordered = receipt.updated_at is not None and receipt.updated_at > (old["status_updated_at"] or old["order_at"])
                    monotone = receipt.filled_qty >= old["filled_qty"]
                    if is_terminal_no_fill_status(old["order_status"]):
                        monotone = monotone and same
                    if not changed and same:
                        _event(cur,key,digest,"DUPLICATE",old,receipt.raw)
                        duplicates += 1
                        continue
                    if not changed and ordered and monotone and not old["review_reason"]:
                        _event(cur,key,digest,"ORDER_STATUS_UPDATE",old,receipt.raw)
                        cur.execute("""UPDATE ab_broker_orders SET filled_qty=%s,order_status=%s,
                          status_updated_at=%s,raw_row=%s::jsonb,file_sha256=%s WHERE receipt_key=%s""",
                          (receipt.filled_qty,receipt.status,receipt.updated_at,raw_json,digest,key))
                        updates += 1
                        continue
                    reason = "ORDER_REVISION_UNORDERED_OR_CONFLICTING"
                else:
                    changed = common_changed or any(old[name] != value for name,value in {
                        "fill_qty":receipt.quantity,"fill_price":receipt.price,"fill_amount":receipt.amount,
                        "filled_at":receipt.occurred_at,"broker_order_id":receipt.order_id or None}.items())
                    missing_old = set(old["missing_fee_fields"] or [])
                    fee_conflict = any(name not in missing_old and name not in receipt.missing_fee_fields
                                       and old[name] != getattr(receipt,name) for name in FEE_FIELDS)
                    if not changed and not fee_conflict and not old["review_reason"]:
                        if receipt.fee_complete and not old["fee_complete"]:
                            _event(cur,key,digest,"FEE_COMPLETED",old,receipt.raw)
                            cur.execute("""UPDATE ab_broker_fills SET commission=%s,tax=%s,transfer_fee=%s,other_fee=%s,
                              fee_complete=true,missing_fee_fields='[]'::jsonb,raw_row=%s::jsonb,file_sha256=%s WHERE receipt_key=%s""",
                              (receipt.commission,receipt.tax,receipt.transfer_fee,receipt.other_fee,raw_json,digest,key))
                            updates += 1
                        else:
                            _event(cur,key,digest,"DUPLICATE",old,receipt.raw)
                            duplicates += 1
                        continue
                    reason = "FILL_REVISION_CONFLICT"
                _event(cur,key,digest,"CONFLICT",old,receipt.raw,reason)
                cur.execute(f"UPDATE {table} SET review_reason=%s WHERE receipt_key=%s",(reason,key))
                conflicts += 1
                continue
            if receipt.kind == "ORDER":
                cur.execute(
                    """INSERT INTO ab_broker_orders(
                       receipt_key,file_sha256,broker,account_alias,broker_order_id,trade_date,order_at,
                       code,side,order_price,order_qty,filled_qty,order_status,raw_row,status_updated_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)
                       ON CONFLICT(receipt_key) DO NOTHING""",
                    (key,digest,broker,account_alias,receipt.order_id,receipt.trade_date,receipt.occurred_at,
                     receipt.code,receipt.side,receipt.price or None,receipt.quantity,receipt.filled_qty,
                     receipt.status,raw_json,receipt.updated_at),
                )
            else:
                cur.execute(
                    """INSERT INTO ab_broker_fills(
                       receipt_key,file_sha256,broker,account_alias,broker_trade_id,broker_order_id,
                       trade_date,filled_at,code,side,fill_price,fill_qty,fill_amount,
                       commission,tax,transfer_fee,other_fee,raw_row,fee_complete,missing_fee_fields)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb)
                       ON CONFLICT(receipt_key) DO NOTHING""",
                    (key,digest,broker,account_alias,receipt.trade_id,receipt.order_id or None,
                     receipt.trade_date,receipt.occurred_at,receipt.code,receipt.side,receipt.price,
                     receipt.quantity,receipt.amount,receipt.commission,receipt.tax,
                     receipt.transfer_fee,receipt.other_fee,raw_json,receipt.fee_complete,json.dumps(receipt.missing_fee_fields)),
                )
            _event(cur,key,digest,"IMPORTED",None,receipt.raw)
    return {"status": "imported", "rows": len(parsed), "sha256": digest,
            "conflicts":conflicts,"updates":updates,"duplicates":duplicates}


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


def reconcile(conn) -> dict:
    counts = {"fills_linked":0,"fills_ambiguous":0,"fills_still_unmatched":0,
              "orders_linked":0,"orders_ambiguous":0,"orders_still_unmatched":0}
    with atomic(conn),conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('ab_receipt_import'))")
        # BUY orders can be linked by a unique sent plan. SELL orders are linked
        # through their matched fills afterwards, never to that day's new BUY plan.
        for table,clock,prefix in (("ab_broker_orders","order_at","orders"),("ab_broker_fills","filled_at","fills")):
            cur.execute(f"SELECT * FROM {table} WHERE match_status='UNMATCHED' ORDER BY {clock},receipt_key")
            for row in _rows(cur):
                if table == "ab_broker_orders" and row["side"] == "SELL":
                    continue
                if row["side"] == "BUY":
                    cur.execute("SELECT plan_key FROM ab_execution_plans WHERE code=%s AND plan_date=%s AND sent_at<=%s",
                                (row["code"],row[clock].date(),row[clock]))
                else:
                    cur.execute("""SELECT DISTINCT plan_key FROM ab_broker_fills WHERE code=%s AND side='BUY'
                        AND match_status='MATCHED' AND broker=%s AND account_alias=%s AND filled_at<=%s""",
                        (row["code"],row["broker"],row["account_alias"],row[clock]))
                candidates=[item[0] for item in cur.fetchall()]
                if len(candidates)==1:
                    cur.execute(f"UPDATE {table} SET plan_key=%s,match_status='MATCHED',match_rule=%s WHERE receipt_key=%s",
                                (candidates[0],"unique_plan_after_delivery" if row["side"]=="BUY" else "unique_account_buy_lot",row["receipt_key"]))
                    counts[prefix+"_linked"]+=1
                elif len(candidates)>1:
                    cur.execute(f"UPDATE {table} SET match_status='AMBIGUOUS' WHERE receipt_key=%s",(row["receipt_key"],))
                    counts[prefix+"_ambiguous"]+=1
                else:
                    counts[prefix+"_still_unmatched"]+=1
        cur.execute("SELECT * FROM ab_broker_orders WHERE side='SELL' AND match_status='UNMATCHED'")
        for row in _rows(cur):
            cur.execute("""SELECT DISTINCT plan_key FROM ab_broker_fills WHERE broker=%s AND account_alias=%s
               AND trade_date=%s AND broker_order_id=%s AND side='SELL' AND match_status='MATCHED'""",
               (row["broker"],row["account_alias"],row["trade_date"],row["broker_order_id"]))
            plans=[item[0] for item in cur.fetchall()]
            if len(plans)==1:
                cur.execute("UPDATE ab_broker_orders SET plan_key=%s,match_status='MATCHED',match_rule='linked_fill_order_id' WHERE receipt_key=%s",(plans[0],row["receipt_key"]))
                counts["orders_linked"]+=1
            else:
                counts["orders_still_unmatched"]+=1
        cur.execute("SELECT plan_key FROM ab_execution_plans ORDER BY sent_at")
        for (plan_key,) in cur.fetchall():
            cur.execute("SELECT * FROM ab_broker_fills WHERE plan_key=%s AND match_status='MATCHED'",(plan_key,))
            fills=_rows(cur)
            cur.execute("SELECT * FROM ab_broker_orders WHERE plan_key=%s AND match_status='MATCHED'",(plan_key,))
            result=evaluate_sample(fills,_rows(cur))
            columns=",".join(f"{key}=%s" for key in result)
            cur.execute(f"UPDATE ab_forward_samples SET {columns},updated_at=now() WHERE plan_key=%s",(*result.values(),plan_key))
    return counts


def progress(conn, target: int = TARGET_SAMPLE_COUNT) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT COUNT(*),COUNT(DISTINCT p.signal_date),
                      COUNT(*) FILTER (WHERE s.sample_status='WAITING_FOR_RECEIPT'),
                      COUNT(*) FILTER (WHERE s.entry_filled_qty>0),
                      COUNT(*) FILTER (WHERE s.sample_status='CLOSED_VERIFIED'),
                      COUNT(*) FILTER (WHERE s.sample_status='ORDER_NO_FILL_VERIFIED'),
                      COUNT(*) FILTER (WHERE s.ambiguity_note IS NOT NULL)
               FROM ab_execution_plans p JOIN ab_forward_samples s USING(plan_key)
               WHERE p.cohort='PROSPECTIVE'"""
        )
        total, signal_days, waiting, filled, closed, no_fill, ambiguities = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM ab_execution_plans WHERE cohort='HISTORICAL_RECOVERY'")
        historical = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM ab_broker_fills WHERE match_status='AMBIGUOUS'")
        ambiguous_receipts = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM ab_broker_orders WHERE match_status='AMBIGUOUS'")
        ambiguous_orders = cur.fetchone()[0]
    return {
        "prospective_samples": total, "historical_recovery_samples": historical,
        "distinct_prospective_signal_dates": signal_days,
        "target_samples": target, "remaining_to_target": max(0, target-closed-no_fill),
        "registered_plans_target_reached":total >= target,
        "verified_outcome_samples":closed+no_fill,
        "target_reached": closed+no_fill >= target, "waiting_for_receipt": waiting,
        "entry_filled_verified": filled, "closed_verified": closed, "no_fill_verified": no_fill,
        "ambiguous_samples": ambiguities, "ambiguous_fills": ambiguous_receipts,
        "ambiguous_orders": ambiguous_orders,
        "profitability_validated": False,
    }


def schema_ready(conn) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('ab_broker_receipt_events') IS NOT NULL")
        return bool(cur.fetchone()[0])


def receipt_status(conn) -> dict:
    """Strictly read-only state for operational/periodic review reports."""
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM ab_broker_receipt_files")
        files=cur.fetchone()[0]
        cur.execute("""SELECT COUNT(*),COUNT(*) FILTER(WHERE NOT fee_complete),
          COUNT(*) FILTER(WHERE match_status='UNMATCHED'),COUNT(*) FILTER(WHERE match_status='AMBIGUOUS'),
          COUNT(*) FILTER(WHERE review_reason IS NOT NULL) FROM ab_broker_fills""")
        fills,fee_incomplete,unmatched,ambiguous,conflicting_fills=cur.fetchone()
        cur.execute("""SELECT COUNT(*),COUNT(*) FILTER(WHERE match_status='UNMATCHED'),
          COUNT(*) FILTER(WHERE match_status='AMBIGUOUS'),COUNT(*) FILTER(WHERE review_reason IS NOT NULL)
          FROM ab_broker_orders""")
        orders,order_unmatched,order_ambiguous,conflicting_orders=cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM ab_broker_receipt_events WHERE event_kind='CONFLICT'")
        conflict_events=cur.fetchone()[0]
        cur.execute("SELECT sample_status,COUNT(*) FROM ab_forward_samples GROUP BY sample_status")
        samples=dict(cur.fetchall())
    review_samples=samples.get("REVIEW_REQUIRED",0)
    issues=fee_incomplete+unmatched+ambiguous+conflicting_fills+order_unmatched+order_ambiguous+conflicting_orders+review_samples
    return {"status":"AWAITING_BROKER_EXPORT" if not (orders or fills) else "REVIEW_REQUIRED" if issues else "RECEIPTS_IMPORTED",
            "total_receipt_files":files,"orders":orders,"fills":fills,"fee_incomplete":fee_incomplete,
            "total_orders":orders,"total_fills":fills,"review_required_samples":review_samples,
            "receipt_conflicts":conflicting_fills+conflicting_orders,"conflict_events":conflict_events,
            "unmatched":unmatched+order_unmatched,"ambiguous":ambiguous+order_ambiguous,"sample_status_counts":samples,
            "orders_submitted":0,"holdings_modified":False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--install-schema", action="store_true")
    parser.add_argument("--sync-plans", action="store_true")
    parser.add_argument("--inbox", type=Path)
    parser.add_argument("--broker", default="generic_csv")
    parser.add_argument("--account-alias", default="primary")
    parser.add_argument("--target", type=int, default=TARGET_SAMPLE_COUNT)
    parser.add_argument("--status",action="store_true",help="Read-only status; never import, sync or reconcile")
    args = parser.parse_args()
    if args.status and (args.install_schema or args.sync_plans or args.inbox):
        parser.error("--status cannot be combined with mutating options")
    if args.inbox and (not args.broker or not args.account_alias):
        parser.error("--broker and --account-alias are required for receipt import")
    from core.l2_pg import connection
    report: dict[str, object] = {"mode": "SHADOW", "orders_submitted": 0, "holdings_modified": False}
    with connection() as conn:
        if args.install_schema:
            install_schema(conn, Path(__file__).with_name("ab_execution_receipt_schema.sql"))
            report["schema"] = "installed"
        if not schema_ready(conn):
            print(json.dumps({**report,"status":"SCHEMA_UPGRADE_REQUIRED"},ensure_ascii=False,indent=2))
            return 2
        if args.sync_plans:
            report["new_plans"] = sync_plans(conn, args.workspace)
        imports = []
        if args.inbox:
            for path in sorted(args.inbox.iterdir()):
                if path.is_file() and path.suffix.lower() in {".csv", ".xlsx", ".xlsm"}:
                    imports.append({"file": path.name, **import_receipt_file(conn, path, broker=args.broker, account_alias=args.account_alias)})
        report["imports"] = imports
        if not args.status:
            report["reconcile"] = reconcile(conn)
        report["progress"] = progress(conn, args.target)
        report["receipts"] = receipt_status(conn)
    print(json.dumps(report, ensure_ascii=False, default=str, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
