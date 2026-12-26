"""Run locally with synthetic data or explicitly provided data files."""

from __future__ import annotations

import argparse
import csv
from datetime import date
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlparse

from trade_review.__main__ import json_value
from trade_review.review import build_report


def emit(result: dict) -> None:
    print(json.dumps(result, ensure_ascii=True, indent=2, default=json_value, allow_nan=False))


def read_json(path: Path) -> dict:
    def unique_fields(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError(f"{path.name}: duplicate JSON key {key!r}")
            fields[key] = value
        return fields

    def finite_number(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError(f"{path.name}: expected a finite JSON number")
        return value

    data = json.loads(
        path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields,
        parse_float=finite_number, parse_constant=finite_number,
    )
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def analyze_market(market: dict) -> dict:
    from core.market_state import detect_market_state
    from core.strategy_adjuster import adjust_strategy_weights

    state, confidence, details = detect_market_state(market)
    if state == "unknown":
        raise ValueError(details.get("error", "insufficient market data"))
    breadth = market["market_breadth"]
    return {
        "market_state": state,
        "breadth_count": breadth["up"] + breadth["down"],
        "confidence": confidence,
        "confidence_kind": "rule_score",
        "strategy_weights": adjust_strategy_weights(state, confidence),
    }


def holdings_risk(holdings: dict) -> dict:
    from core.risk_manager import RiskManager

    if not isinstance(holdings, dict):
        raise ValueError("risk must be an object with probability and severity")
    probability = holdings.get("probability")
    severity = holdings.get("severity")
    level = RiskManager().assess_trade_risk(probability, severity)
    return {
        "risk_level": level.value,
        "success_probability": probability,
        "loss_fraction_if_failed": severity,
    }


def _read_history_csv(path: Path):
    """Keep the input as text until the domain checks have validated every field."""
    import pandas as pd

    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        columns = [name.strip() for name in next(reader, [])]
        if not columns or not all(columns):
            raise ValueError(f"{path.name}: missing or empty CSV column name")
        seen = set()
        for name in columns:
            if name.casefold() in seen:
                raise ValueError(f"{path.name}: duplicate CSV column {name!r}")
            seen.add(name.casefold())
        rows = []
        for row in reader:
            if not row:
                continue
            if len(row) != len(columns):
                raise ValueError(
                    f"{path.name} line {reader.line_num}: expected {len(columns)} fields, got {len(row)}"
                )
            rows.append(row)
    return pd.DataFrame(rows, columns=columns)


def historical_outcome(
    trade_date: str, signal_close: float, csv_path: Path, *, calendar_path: Path | None = None,
) -> dict:
    from core.outcome_backfill import compute_outcome

    daily = _read_history_csv(csv_path)
    trading_dates = None
    if calendar_path is not None:
        calendar = _read_history_csv(calendar_path)
        if "trade_date" not in calendar.columns:
            raise ValueError("calendar CSV requires a trade_date column")
        trading_dates = calendar["trade_date"]
    signal = {"trade_date": trade_date, "raw_result_json": json.dumps({"close": signal_close})}
    return compute_outcome(signal, daily, trading_dates=trading_dates)


def demo(*, review_only: bool = False) -> dict:
    example_dir = Path(__file__).resolve().parents[1] / "examples"
    review = build_report(example_dir / "signals.csv", example_dir / "receipts.csv")
    if review_only:
        return {"mode": "synthetic_demo", "trade_review": review}

    from core.market_crosscheck import amount_consistency

    inputs = read_json(example_dir / "market_snapshot.json")
    crosscheck = amount_consistency(
        [{"code": "000000", "total_turnover": 1000000}],
        {"000000": {"amount": 1000}},
    )
    result = historical_outcome("2026-01-05", 10, example_dir / "historical_prices.csv")
    return {
        "mode": "synthetic_demo",
        "data_check": {
            "compared_records": crosscheck["compared_count"],
            "missing_records": crosscheck["missing_count"],
        },
        "market": analyze_market(inputs["market"]),
        "risk": holdings_risk(inputs["risk"]),
        "historical_outcome": result,
        "trade_review": review,
    }


def query_daily(code: str, start: str, end: str) -> dict:
    from core.tushare_client import ts_call

    if not re.fullmatch(r"\d{6}\.(?:SH|SZ|BJ)", code):
        raise ValueError("a Tushare symbol must have six digits and an exchange suffix")
    start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
    if start_date > end_date:
        raise ValueError("start must be on or before end")
    if not os.environ.get("TUSHARE_TOKEN", "").strip():
        raise ValueError("set TUSHARE_TOKEN in the process environment")
    data = ts_call(
        "daily", use_cache=False, ts_code=code,
        start_date=start_date.strftime("%Y%m%d"), end_date=end_date.strftime("%Y%m%d"),
    )
    if data.empty:
        raise ValueError("Tushare returned no daily observations for this request")
    return {"source": "tushare", "rows": json.loads(data.to_json(orient="records"))}


def queue_report(input_path: Path, queue_dir: Path) -> dict:
    from core.notification_gateway import enqueue_text

    content = input_path.read_text(encoding="utf-8-sig").strip()
    if not content:
        raise ValueError("expected a nonempty report")
    if not enqueue_text(content, source="ashare_assistant", event_type="research_report", queue_root=queue_dir):
        raise ValueError("report could not be added to the local queue")
    return {"queued": True}


def notification_dispatcher(queue_dir: Path):
    from services.supervisor.notification_dispatcher import NotificationDispatcher

    return NotificationDispatcher(queue_root=queue_dir, state_path=queue_dir / "dispatcher_state.json")


def dispatch(queue_dir: Path) -> dict:
    webhook = os.environ.get("OPENCLAW_FEISHU_WEBHOOK", "")
    address = urlparse(webhook)
    if address.scheme != "https" or address.hostname not in {"open.feishu.cn", "open.larksuite.com"}:
        raise ValueError("set OPENCLAW_FEISHU_WEBHOOK to your Feishu or Lark bot URL")
    if not address.path.startswith("/open-apis/bot/v2/hook/"):
        raise ValueError("expected a Feishu or Lark custom bot webhook")
    return notification_dispatcher(queue_dir).drain()


def tasks() -> dict:
    from scheduled_push.config import TASKS, TIME_WINDOWS

    return {
        "tasks": [
            {field: task[field] for field in ("name", "window", "trade_day_only", "once_daily")}
            for task in TASKS
        ],
        "windows": TIME_WINDOWS,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="A-share market research and local trade review")
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("demo", help="Run the combined synthetic scenario offline")
    sample.add_argument("--review-only", action="store_true",
                        help="Reconcile only the two example CSV files using the Python standard library")
    market = commands.add_parser("market", help="Analyze a user-provided market and risk snapshot")
    market.add_argument("--input", type=Path, required=True)
    stock = commands.add_parser("stock", help="Explain a single stock, prior outcomes and market weights offline")
    stock.add_argument("--input", type=Path, required=True)
    stock.add_argument("--html", type=Path, help="Write the Chinese stock report instead of JSON")
    replay = commands.add_parser("outcome", help="Replay a historical signal against daily price rows")
    replay.add_argument("--date", required=True)
    replay.add_argument("--close", type=float, required=True)
    replay.add_argument("--prices", type=Path, required=True)
    replay.add_argument("--calendar", type=Path, help="CSV of trading dates including the signal and next five sessions")
    review = commands.add_parser("review", help="Reconcile historical signals and broker receipts")
    review.add_argument("--signals", type=Path, required=True)
    review.add_argument("--receipts", type=Path, required=True)
    for report_command in (sample, review):
        report_command.add_argument("--html", type=Path, metavar="PATH", help="Write a standalone .html report")
    daily = commands.add_parser("daily", help="Fetch daily prices using your Tushare access")
    daily.add_argument("--code", required=True)
    daily.add_argument("--start", required=True)
    daily.add_argument("--end", required=True)
    queue = commands.add_parser("queue", help="Queue a local text report")
    queue.add_argument("--input", type=Path, required=True)
    queue.add_argument("--dir", type=Path, default=Path("var/notifications"))
    sender = commands.add_parser("dispatch", help="Deliver queued reports to your configured Feishu bot")
    sender.add_argument("--dir", type=Path, default=Path("var/notifications"))
    resolve = commands.add_parser("resolve", help="Record a checked notification outcome locally without sending")
    resolve.add_argument("--dir", type=Path, default=Path("var/notifications"))
    resolve.add_argument("--id", required=True, help="Message ID from the unconfirmed folder")
    resolve.add_argument("--outcome", choices=("received", "not-received"), required=True)
    commands.add_parser("tasks", help="List the existing task schedule without starting it")
    args = parser.parse_args()

    try:
        if args.command == "demo":
            result = demo(review_only=args.review_only)
        elif args.command == "market":
            snapshot = read_json(args.input)
            result = {"market": analyze_market(snapshot["market"]), "risk": holdings_risk(snapshot["risk"])}
        elif args.command == "stock":
            from .stock import build_stock_report

            if args.html and args.input.resolve() == args.html.resolve():
                raise ValueError("输入文件和报告路径不能相同")
            result = build_stock_report(read_json(args.input))
        elif args.command == "outcome":
            result = historical_outcome(args.date, args.close, args.prices, calendar_path=args.calendar)
        elif args.command == "review":
            if args.html and args.html.resolve() in (args.signals.resolve(), args.receipts.resolve()):
                raise ValueError("输入文件和报告路径不能相同")
            result = build_report(args.signals, args.receipts)
        elif args.command == "daily":
            result = query_daily(args.code, args.start, args.end)
        elif args.command == "queue":
            result = queue_report(args.input, args.dir)
        elif args.command == "dispatch":
            result = dispatch(args.dir)
        elif args.command == "resolve":
            result = notification_dispatcher(args.dir).resolve_unconfirmed(
                args.id, delivered=args.outcome == "received",
            )
        else:
            result = tasks()
        report_path = getattr(args, "html", None)
        if report_path is None:
            emit(result)
        else:
            from .report import write_report

            if args.command == "stock":
                from .report import write_html
                from .stock_report import render_stock

                write_html(report_path, render_stock(result))
            elif args.command == "demo":
                write_report(report_path, result["trade_review"], demo=result)
            else:
                write_report(report_path, result)
            print(f"HTML report: {report_path.resolve()}")
    except ModuleNotFoundError as exc:
        if args.command == "demo" and not args.review_only:
            parser.exit(2, f"ashare_assistant: {exc}. Install the full demo dependencies with "
                           "python -m pip install -r requirements.txt or use "
                           "python -m ashare_assistant demo --review-only for offline reconciliation.\n")
        parser.exit(2, f"ashare_assistant: {exc}\n")
    except (OSError, ValueError, KeyError, TypeError, ImportError, csv.Error) as exc:
        parser.exit(2, f"ashare_assistant: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
