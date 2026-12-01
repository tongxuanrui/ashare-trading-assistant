"""Create an auditable report from explicitly linked historical records."""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import io
from pathlib import Path

from .receipts import ALIASES, CN_TZ, Receipt, evaluate_sample, normalize_code, parse_receipt


@dataclass(frozen=True)
class Signal:
    identifier: str
    observed_at: datetime
    code: str
    engine_version: str


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]], str]:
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
    for row in content:
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(headers):
            raise ValueError(f"{path.name}:{content.line_num}: incorrect number of columns")
        rows.append(dict(zip(headers, (cell.strip() for cell in row))))
    return headers, rows, sha256(data).hexdigest()


def load_signals(path: Path) -> tuple[dict[str, Signal], str]:
    headers, rows, digest = read_csv(path)
    required = {"signal_id", "observed_at", "code", "engine_version"}
    if missing := required.difference(headers):
        raise ValueError(f"{path.name}: missing columns {', '.join(sorted(missing))}")
    signals = {}
    for index, row in enumerate(rows, 2):
        identifier = row["signal_id"]
        if not identifier or identifier in signals or not row["engine_version"]:
            raise ValueError(f"{path.name}: record {index} requires a unique signal ID and engine version")
        try:
            observed_at = datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00"))
            if observed_at.utcoffset() is None or "T" not in row["observed_at"]:
                raise ValueError("observed_at requires an ISO 8601 timestamp with an explicit offset")
            code = normalize_code(row["code"])
        except ValueError as exc:
            raise ValueError(f"{path.name}: record {index}: {exc}") from exc
        signals[identifier] = Signal(identifier, observed_at.astimezone(CN_TZ), code, row["engine_version"])
    if not signals:
        raise ValueError(f"{path.name}: expected at least one signal")
    return signals, digest


def load_receipts(
    path: Path, signals: dict[str, Signal]
) -> tuple[dict[str, list[Receipt]], int, int, str]:
    headers, rows, digest = read_csv(path)
    for required in ("trade_date", "time", "code", "side"):
        if not set(ALIASES[required]).intersection(headers):
            raise ValueError(f"{path.name}: missing receipt column {required}")
    groups: dict[str, list[Receipt]] = {identifier: [] for identifier in signals}
    seen = {}
    duplicate_count = unlinked_count = 0
    accounts = {row["account_alias"] for row in rows if row.get("account_alias")}
    brokers = {row["broker"] for row in rows if row.get("broker")}
    if len(accounts) > 1 or len(brokers) > 1:
        raise ValueError(f"{path.name}: split receipts by broker and account before reviewing")
    for index, row in enumerate(rows, 2):
        try:
            receipt = parse_receipt(row)
        except (ValueError, ArithmeticError) as exc:
            raise ValueError(f"{path.name}: record {index}: {exc}") from exc
        identifier = row.get("signal_id", "")
        external_id = receipt.trade_id if receipt.kind == "FILL" else receipt.order_id
        key = (receipt.kind, receipt.trade_date, external_id)
        normalized = (identifier, replace(receipt, raw={}))
        if key in seen:
            if seen[key] != normalized:
                raise ValueError(f"{path.name}: conflicting repeat of receipt at record {index}")
            duplicate_count += 1
            continue
        seen[key] = normalized
        if not identifier:
            unlinked_count += 1
            continue
        signal = signals.get(identifier)
        if signal is None or signal.code != receipt.code or receipt.occurred_at < signal.observed_at:
            raise ValueError(f"{path.name}: record {index} has an invalid signal link")
        groups[identifier].append(receipt)
    return groups, duplicate_count, unlinked_count, digest


def as_execution_row(receipt: Receipt) -> dict:
    return {
        "broker": "local-export",
        "account_alias": "single-account",
        "side": receipt.side,
        "broker_order_id": receipt.order_id,
        "trade_date": receipt.trade_date,
        "filled_at": receipt.occurred_at,
        "receipt_key": receipt.trade_id,
        "fill_qty": receipt.filled_qty,
        "filled_qty": receipt.filled_qty,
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
    result = evaluate_sample(fills, orders)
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
