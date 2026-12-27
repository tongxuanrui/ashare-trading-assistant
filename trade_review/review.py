"""Create an auditable report from explicitly linked historical records."""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import io
from pathlib import Path

from .receipts import ALIASES, CN_TZ, Receipt, check_identifier, evaluate_sample, parse_receipt, parse_symbol


@dataclass(frozen=True)
class Signal:
    identifier: str
    observed_at: datetime
    code: str
    engine_version: str
    exchange: str | None = None


def read_csv(path: Path) -> tuple[list[str], list[tuple[int, dict[str, str]]], str]:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030")
    content = csv.reader(io.StringIO(text, newline=""), strict=True)
    headers = [header.strip() for header in next(content, ())]
    if not headers or "" in headers or len(headers) != len(set(headers)):
        raise ValueError(f"{path.name}: expected distinct, nonempty CSV headers")
    rows = []
    next_line = content.line_num + 1
    for row in content:
        line, next_line = next_line, content.line_num + 1
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(headers):
            raise ValueError(f"{path.name}:{line}: incorrect number of columns")
        rows.append((line, dict(zip(headers, (cell.strip() for cell in row)))))
    return headers, rows, sha256(data).hexdigest()


def load_signals(path: Path) -> tuple[dict[str, Signal], str]:
    headers, rows, digest = read_csv(path)
    required = {"signal_id", "observed_at", "code", "engine_version"}
    if missing := required.difference(headers):
        raise ValueError(f"{path.name}: missing columns {', '.join(sorted(missing))}")
    signals = {}
    for index, row in rows:
        identifier = row["signal_id"]
        if not identifier or identifier in signals or not row["engine_version"]:
            raise ValueError(f"{path.name}: record {index} requires a unique signal ID and engine version")
        try:
            check_identifier(identifier, "signal_id")
            observed_at = datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00"))
            if observed_at.utcoffset() is None or "T" not in row["observed_at"]:
                raise ValueError("observed_at requires an ISO 8601 timestamp with an explicit offset")
            code, exchange = parse_symbol(row["code"])
        except ValueError as exc:
            raise ValueError(f"{path.name}: record {index}: {exc}") from exc
        signals[identifier] = Signal(identifier, observed_at.astimezone(CN_TZ), code, row["engine_version"], exchange)
    if not signals:
        raise ValueError(f"{path.name}: expected at least one signal")
    return signals, digest


def load_receipts(
    path: Path, signals: dict[str, Signal]
) -> tuple[dict[str, list[Receipt]], int, int, str]:
    headers, rows, digest = read_csv(path)
    if "signal_id" not in headers:
        raise ValueError(f"{path.name}: missing receipt column signal_id")
    for required in ("trade_date", "time", "code", "side"):
        if not set(ALIASES[required]).intersection(headers):
            raise ValueError(f"{path.name}: missing receipt column {required}")
    groups: dict[str, list[Receipt]] = {identifier: [] for identifier in signals}
    seen = {}
    order_links = {}
    exchanges = {key: signal.exchange for key, signal in signals.items() if signal.exchange}
    duplicate_count = unlinked_count = 0
    account = None
    for index, row in rows:
        current = (row.get("broker"), row.get("account_alias"))
        if account is None:
            account = current
        elif current != account:
            raise ValueError(f"{path.name}: record {index}: split receipts by broker and account before reviewing")
        try:
            check_identifier(row["signal_id"], "signal_id")
            receipt = replace(parse_receipt(row), source_line=index)
        except (ValueError, ArithmeticError) as exc:
            raise ValueError(f"{path.name}: record {index}: {exc}") from exc
        identifier = row["signal_id"]
        external_id = receipt.trade_id if receipt.kind == "FILL" else receipt.order_id
        key = (receipt.kind, receipt.trade_date, external_id)
        normalized = (identifier, replace(receipt, raw={}))
        if key in seen:
            if seen[key] != normalized:
                raise ValueError(f"{path.name}: conflicting repeat of receipt at record {index}")
            duplicate_count += 1
            continue
        seen[key] = normalized
        if receipt.order_id:
            order_key = (receipt.trade_date, receipt.order_id)
            owner, first_line = order_links.setdefault(order_key, (identifier, index))
            if owner != identifier:
                raise ValueError(f"{path.name}: records {first_line} and {index}: conflicting signal links for one order")
        if not identifier:
            unlinked_count += 1
            continue
        signal = signals.get(identifier)
        first_event = receipt.declared_order_at or receipt.occurred_at
        if signal is None or signal.code != receipt.code or first_event < signal.observed_at:
            raise ValueError(f"{path.name}: record {index} has an invalid signal link")
        if receipt.exchange and exchanges.setdefault(identifier, receipt.exchange) != receipt.exchange:
            raise ValueError(f"{path.name}: record {index}: conflicting exchanges for one signal")
        groups[identifier].append(receipt)
    return groups, duplicate_count, unlinked_count, digest


def as_execution_row(receipt: Receipt) -> dict:
    return {
        "broker": "local-export",
        "account_alias": "single-account",
        "source_line": receipt.source_line,
        "code": receipt.code,
        "side": receipt.side,
        "broker_order_id": receipt.order_id,
        "trade_date": receipt.trade_date,
        "filled_at": receipt.occurred_at,
        "receipt_key": receipt.trade_id,
        "fill_qty": receipt.filled_qty,
        "filled_qty": receipt.filled_qty,
        "order_qty": receipt.quantity if receipt.kind == "ORDER" else receipt.declared_order_qty,
        "fill_amount": receipt.amount,
        "fill_price": receipt.price,
        "order_status": receipt.status,
        "fee_complete": receipt.fee_complete,
        "commission": receipt.commission,
        "tax": receipt.tax,
        "transfer_fee": receipt.transfer_fee,
        "other_fee": receipt.other_fee,
    }


def inspect_execution(receipts: list[Receipt]) -> dict:
    fills = [as_execution_row(item) for item in receipts if item.kind == "FILL"]
    orders = [as_execution_row(item) for item in receipts if item.kind == "ORDER"]
    review_lines = {
        item.source_line for item in receipts
        if item.source_line and item.kind == "FILL" and item.missing_fee_fields
    }
    result = evaluate_sample(fills, orders, review_lines=review_lines)
    result["review_lines"] = sorted(review_lines)
    result["missing_fee_fields"] = sorted({
        field for item in receipts if item.kind == "FILL" for field in item.missing_fee_fields
    })
    return result


def build_report(signal_csv: Path, receipt_csv: Path) -> dict:
    signals, signal_hash = load_signals(signal_csv)
    groups, duplicates, unlinked, receipt_hash = load_receipts(receipt_csv, signals)
    return {
        "schema_version": 1,
        "inputs": {"signals_sha256": signal_hash, "receipts_sha256": receipt_hash},
        "duplicate_receipts": duplicates,
        "unlinked_receipts": unlinked,
        "signals": [{
            "signal_id": signal.identifier,
            "observed_at": signal.observed_at.isoformat(),
            "code": signal.code,
            "engine_version": signal.engine_version,
            **inspect_execution(groups[signal.identifier]),
        } for signal in signals.values()],
    }
