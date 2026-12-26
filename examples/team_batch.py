"""Run the team screen on a batch of same-day stock snapshots."""

import argparse
import csv
from datetime import date
import json
from pathlib import Path
import re

from ashare_assistant.__main__ import read_json
from ashare_assistant.stock import build_stock_report
from examples.team_screen import team_screen


def read_industry(path):
    """Match each stock to its industry's percentage change on the same day."""
    changes = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != ["date", "code", "change_pct"]:
            raise ValueError("行业对照表首行应为 date,code,change_pct")
        for row in reader:
            if not row:
                continue
            try:
                day, code, text = row
                session = date.fromisoformat(day)
                if session.isoformat() != day or session.weekday() >= 5 or not re.fullmatch("[0-9]{6}", code):
                    raise ValueError
                text = text.strip()
                if text and not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
                    raise ValueError
                value = float(text) if text else None
                if value is not None and not -100 <= value <= 100_000:
                    raise ValueError
            except ValueError as exc:
                raise ValueError(f"行业对照表第 {reader.line_num} 行的日期、代码或涨跌幅有误") from exc
            if (day, code) in changes:
                raise ValueError(f"行业对照表第 {reader.line_num} 行日期和股票代码重复")
            changes[(day, code)] = value
    return changes


def screen_files(paths, industry):
    """Keep one row per stock and prevent simulated inputs from joining real results."""
    changes = read_industry(industry)
    rows = []
    seen = set()
    for path in paths:
        report = build_stock_report(read_json(path))
        stock = report["stock"]
        if stock["code"] in seen:
            raise ValueError("同一批次不能重复输入同一股票")
        if rows and (stock["date"], stock["synthetic"]) != (rows[0]["date"], rows[0]["synthetic"]):
            raise ValueError("同一批次需使用同一日期，真实与虚构快照请分开处理")
        seen.add(stock["code"])
        missing = list(report["review"]["missing"])
        if changes.get((stock["date"], stock["code"])) is None:
            missing.append("缺少当日该股的行业涨跌幅。")
        rows.append({
            **team_screen(report, changes),
            "synthetic": stock["synthetic"],
            "base_reason": report["selection"]["reason"],
            "reasons": report["review"]["reasons"],
            "missing": missing,
        })
    if not rows:
        raise ValueError("请至少提供一份个股快照")
    return {"schema": "team-screen-v1", "results": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", type=Path, required=True, help="stock snapshot JSON files")
    parser.add_argument("--industry", type=Path, required=True, help="CSV with date,code,change_pct")
    args = parser.parse_args(argv)
    try:
        result = screen_files(args.input, args.industry)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
