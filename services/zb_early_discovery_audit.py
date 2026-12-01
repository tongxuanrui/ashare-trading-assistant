# -*- coding: utf-8 -*-
"""Audit whether the ZB/AB gates discover 3-5 session winners early.

This is an offline, no-lookahead audit.  It reads the historical daily
100-stock snapshots exactly as they existed, PostgreSQL ClickHouse-derived
daily L2 features, and explicit unadjusted Tushare daily/moneyflow fields.
It does not import, execute, or modify the locked V5.2/V6.2 engines.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import statistics
import sys
from typing import Iterable, Mapping, Sequence


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy
from core.channel_b_scanner import position_tier
from core.zb_early_observation import classify_early_observation


ARCHIVE = ROOT / "data" / "v52_daily" / "archive"
OUTPUT = ROOT / "data" / "strategy_replay" / "zb_early_discovery_audit.json"
REPORT = OUTPUT.with_suffix(".md")
FROZEN_DIR = ROOT / "data" / "strategy_replay" / "frozen"
MIN_ARCHIVE_RESULTS = 90
MIN_SCORE = 60.0


def bare(value: object) -> str:
    return str(value or "").split(".")[0][:6]


def is_tradeable_mainboard(code: str) -> bool:
    return not bare(code).startswith(("300", "301", "688"))


def load_archives(limit_days: int) -> tuple[list[str], dict, dict]:
    """Load only complete standard MQTT-pool archives, never locked fallbacks."""
    payloads: list[tuple[str, dict]] = []
    for path in sorted(ARCHIVE.glob("v52_20*_close.json")):
        day = path.stem[4:12]
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        quality = payload.get("quality") or {}
        results = payload.get("results") or []
        if (
            len(results) < MIN_ARCHIVE_RESULTS
            or not quality.get("quality_passed")
            or float(quality.get("input_coverage") or 0) < 0.96
        ):
            continue
        payloads.append((day, payload))
    payloads = payloads[-max(1, int(limit_days)):]
    dates = [day for day, _ in payloads]
    scores: dict[tuple[str, str], dict] = {}
    universes: dict[str, set[str]] = {}
    for day, payload in payloads:
        codes = set()
        for row in payload.get("results") or []:
            code = bare(row.get("code"))
            if not code:
                continue
            scores[(code, day)] = dict(row)
            codes.add(code)
        universes[day] = codes
    return dates, scores, universes


def market_calendar(pro, first: str, last: str) -> list[str]:
    frame = pro.trade_cal(
        exchange="SSE", start_date=first, end_date=last,
        is_open="1", fields="cal_date,is_open",
    )
    if frame is None or frame.empty:
        raise RuntimeError("trade calendar unavailable")
    return sorted({str(value) for value in frame["cal_date"].tolist()})


def load_market(pro, dates: Sequence[str], codes: set[str]):
    prices: dict[str, dict[str, dict]] = defaultdict(dict)
    moneyflow: dict[str, dict[str, float]] = defaultdict(dict)
    for day in dates:
        frame = pro.daily(
            trade_date=day,
            fields="ts_code,trade_date,open,high,low,close,pre_close,pct_chg",
        )
        if frame is not None:
            for row in frame.to_dict("records"):
                code = bare(row.get("ts_code"))
                if code in codes:
                    prices[code][day] = {
                        key: float(row.get(key) or 0)
                        for key in ("open", "high", "low", "close", "pre_close", "pct_chg")
                    }
        frame = pro.moneyflow(
            trade_date=day,
            fields="ts_code,trade_date,net_mf_amount",
        )
        if frame is not None:
            for row in frame.to_dict("records"):
                code = bare(row.get("ts_code"))
                if code in codes:
                    moneyflow[code][day] = float(row.get("net_mf_amount") or 0)
    return dict(prices), dict(moneyflow)


def load_ch_features(codes: set[str], first: str, last: str) -> dict:
    rows = fetchall_dict(
        """SELECT code,to_char(trade_date,'YYYYMMDD') AS trade_day,
                  super_net_1m,completeness_status
           FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date BETWEEN %s::date AND %s::date""",
        (
            sorted(codes),
            datetime.strptime(first, "%Y%m%d").date(),
            datetime.strptime(last, "%Y%m%d").date(),
        ),
    )
    return {(row["code"], row["trade_day"]): row for row in rows}


def gate_state(score_rows: Sequence[Mapping], ch_rows: Sequence[Mapping],
               mf_values: Sequence[float]) -> dict:
    values = [float(row.get("score") or 0) for row in score_rows]
    current = score_rows[-1]
    raw_pma20 = current.get("pma20")
    raw_pct = current.get("pct_chg")
    pma20 = 999.0 if raw_pma20 is None else float(raw_pma20)
    pct = 0.0 if raw_pct is None else float(raw_pct)
    ch_values = [float(row.get("super_net_1m") or 0) for row in ch_rows]
    strict_a = (
        values[-1] >= MIN_SCORE
        and values[-1] >= values[-2] >= values[-3]
        and values[-1] > values[-3]
    )
    low = position_tier({"pma20": pma20, "pct_chg": pct}) is not None
    b = sum(mf_values) > 0 and sum(value > 0 for value in mf_values) >= 2
    ch = (
        all(row.get("completeness_status") == "COMPLETE" for row in ch_rows)
        and sum(ch_values) > 0
        and sum(value > 0 for value in ch_values) >= 2
    )
    return {
        "score_ok": values[-1] >= MIN_SCORE,
        "A": strict_a,
        "low": low,
        "B": b,
        "CH": ch,
        "scores": values,
        "pma20": pma20,
        "pct_chg": pct,
        "mf_total": sum(mf_values),
        "ch_total": sum(ch_values),
    }


def variant_flags(g: Mapping) -> dict[str, bool]:
    score = bool(g["score_ok"])
    gates = [bool(g[key]) for key in ("A", "low", "B", "CH")]
    current_turn = (
        score
        and g["scores"][-1] > g["scores"][-2]
        and g["scores"][-1] - g["scores"][-2] >= 5
    )
    relaxed_a = score and g["scores"][-1] > g["scores"][0]
    asymmetric_low = -12.0 <= g["pma20"] <= 5.0 and g["pct_chg"] <= 5.0
    flags = {
        "baseline_4of4": score and all(gates),
        "drop_A": score and all(g[key] for key in ("low", "B", "CH")),
        "drop_low": score and all(g[key] for key in ("A", "B", "CH")),
        "drop_B": score and all(g[key] for key in ("A", "low", "CH")),
        "drop_CH": score and all(g[key] for key in ("A", "low", "B")),
        "three_of_four": score and sum(gates) >= 3,
        "A_end_above_start": relaxed_a and all(g[key] for key in ("low", "B", "CH")),
        "low_asymmetric_12": score and asymmetric_low and all(g[key] for key in ("A", "B", "CH")),
        "flow_either": score and g["A"] and g["low"] and (g["B"] or g["CH"]),
        "turn_plus_flow": current_turn and asymmetric_low and (g["B"] or g["CH"]),
    }
    flags["early_observation_layer"] = classify_early_observation({
        **g,
        "evidence_complete": True,
    }) is not None
    return flags


def event_outcome(code: str, day: str, calendar: Sequence[str], prices: Mapping) -> dict | None:
    try:
        index = calendar.index(day)
    except ValueError:
        return None
    entry = prices.get(code, {}).get(day)
    if not entry or float(entry.get("close") or 0) <= 0:
        return None
    base = float(entry["close"])
    result = {}
    future_rows = []
    for offset in range(1, 6):
        if index + offset >= len(calendar):
            break
        future_day = calendar[index + offset]
        row = prices.get(code, {}).get(future_day)
        if not row:
            continue
        future_rows.append((offset, future_day, row))
        result[f"ret_{offset}d"] = (float(row["close"]) / base - 1) * 100
    if not future_rows:
        return None
    result["mfe_5d"] = max(float(row["high"]) / base - 1 for _, _, row in future_rows) * 100
    result["mae_5d"] = min(float(row["low"]) / base - 1 for _, _, row in future_rows) * 100
    lead = next(
        (offset for offset, _, row in future_rows if float(row["high"]) >= base * 1.05),
        None,
    )
    result["sessions_before_5pct"] = lead
    result["future_sessions"] = len(future_rows)
    return result


def metric(rows: Sequence[Mapping], variant: str) -> dict:
    selected = [row for row in rows if row["variants"].get(variant)]
    complete3 = [row for row in selected if "ret_3d" in row["outcome"]]
    complete5 = [row for row in selected if "ret_5d" in row["outcome"]]
    winner5 = [row for row in rows if row["outcome"].get("mfe_5d", -999) >= 5]
    captured = [row for row in winner5 if row["variants"].get(variant)]
    def values(items: Sequence[Mapping], key: str) -> list[float]:
        return [float(item["outcome"][key]) for item in items if key in item["outcome"]]
    ret3, ret5 = values(complete3, "ret_3d"), values(complete5, "ret_5d")
    leads = [row["outcome"]["sessions_before_5pct"] for row in selected
             if row["outcome"].get("sessions_before_5pct") is not None]
    return {
        "signals": len(selected),
        "active_days": len({row["signal_date"] for row in selected}),
        "three_day_samples": len(ret3),
        "three_day_win_rate": sum(value > 0 for value in ret3) / len(ret3) if ret3 else None,
        "three_day_3pct_rate": sum(value >= 3 for value in ret3) / len(ret3) if ret3 else None,
        "three_day_mean": statistics.fmean(ret3) if ret3 else None,
        "five_day_samples": len(ret5),
        "five_day_win_rate": sum(value > 0 for value in ret5) / len(ret5) if ret5 else None,
        "five_day_5pct_rate": sum(value >= 5 for value in ret5) / len(ret5) if ret5 else None,
        "five_day_mean": statistics.fmean(ret5) if ret5 else None,
        "winner5_population": len(winner5),
        "winner5_captured": len(captured),
        "winner5_recall": len(captured) / len(winner5) if winner5 else None,
        "mean_sessions_before_5pct": statistics.fmean(leads) if leads else None,
        "mean_mae_5d": statistics.fmean(values(selected, "mae_5d")) if selected else None,
    }


def split_rows(rows: Sequence[Mapping]) -> tuple[list, list]:
    dates = sorted({row["signal_date"] for row in rows})
    cut = max(1, int(len(dates) * 0.7))
    development = set(dates[:cut])
    return (
        [row for row in rows if row["signal_date"] in development],
        [row for row in rows if row["signal_date"] not in development],
    )


def run(days: int = 60, *, include_events: bool = False) -> dict:
    dates, scores, universes = load_archives(days)
    if len(dates) < 30:
        raise RuntimeError(f"fewer than 30 complete front-100 archives: {len(dates)}")
    pro = get_proxy()
    end = datetime.now().strftime("%Y%m%d")
    calendar = market_calendar(pro, dates[0], end)
    codes = set().union(*(universes[day] for day in dates))
    prices, moneyflow = load_market(pro, calendar, codes)
    ch = load_ch_features(codes, dates[0], calendar[-1])
    date_position = {day: index for index, day in enumerate(calendar)}
    rows = []
    failures = Counter()
    for day in dates:
        index = date_position.get(day)
        if index is None or index < 2:
            continue
        window = calendar[index - 2:index + 1]
        if any(value not in universes for value in window):
            failures["missing_consecutive_archive"] += len(universes[day])
            continue
        for code in sorted(universes[day]):
            score_rows = [scores.get((code, value)) for value in window]
            ch_rows = [ch.get((code, value)) for value in window]
            mf_values = [moneyflow.get(code, {}).get(value) for value in window]
            if not all(score_rows):
                failures["score"] += 1
                continue
            if not all(ch_rows):
                failures["ch"] += 1
                continue
            if any(value is None for value in mf_values):
                failures["moneyflow"] += 1
                continue
            outcome = event_outcome(code, day, calendar, prices)
            if not outcome:
                failures["outcome"] += 1
                continue
            gates = gate_state(score_rows, ch_rows, mf_values)
            rows.append({
                "signal_date": day,
                "code": code,
                "tradeable_mainboard": is_tradeable_mainboard(code),
                "gates": gates,
                "variants": variant_flags(gates),
                "outcome": outcome,
            })
    variants = list(variant_flags({
        "score_ok": True, "A": True, "low": True, "B": True, "CH": True,
        "scores": [60, 60, 61], "pma20": 0, "pct_chg": 0,
    }))
    mainboard = [row for row in rows if row["tradeable_mainboard"]]
    development, holdout = split_rows(mainboard)
    gate_counts = {
        gate: sum(bool(row["gates"][gate]) for row in mainboard)
        for gate in ("score_ok", "A", "low", "B", "CH")
    }
    missed = [
        row for row in mainboard
        if row["outcome"].get("mfe_5d", -999) >= 5
        and not row["variants"]["baseline_4of4"]
    ]
    missed.sort(key=lambda row: -float(row["outcome"]["mfe_5d"]))
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "method": {
            "signal_time": "D close; earliest executable price is D+1 open",
            "universe": "each day's complete standard V5.2 MQTT top-100 archive",
            "future_data_in_signal": False,
            "primary_scope": "tradeable mainboard; 300/301/688 excluded",
            "winner_definition": "future five-session high reaches +5% from signal close",
            "development_holdout": "chronological 70/30 split; variants predeclared",
            "limitations": [
                "available complete standard archives cover about 60 sessions, not a full market cycle",
                "event metrics are not an account simulation",
                "Tushare/CH final daily values imply next-session execution, never same-day execution",
            ],
        },
        "coverage": {
            "archive_dates": dates,
            "complete_archive_days": len(dates),
            "event_rows_all_boards": len(rows),
            "event_rows_mainboard": len(mainboard),
            "development_rows": len(development),
            "holdout_rows": len(holdout),
            "data_failures": dict(failures),
            "gate_pass_counts_mainboard": gate_counts,
        },
        "results": {
            variant: {
                "full": metric(mainboard, variant),
                "development": metric(development, variant),
                "holdout": metric(holdout, variant),
            }
            for variant in variants
        },
        "top_baseline_misses": missed[:50],
    }
    if include_events:
        payload["frozen_events_mainboard"] = mainboard
    return payload


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def canonical_sha256(value: object) -> str:
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest().upper()


def write_frozen_replay(payload: Mapping, output: Path) -> dict:
    """Freeze every derived event plus hashes of all source snapshots/cores."""
    events = list(payload.get("frozen_events_mainboard") or [])
    if not events:
        raise RuntimeError("payload has no frozen events; run(include_events=True) required")
    archive_files = []
    for day in payload["coverage"]["archive_dates"]:
        path = ARCHIVE / f"v52_{day}_close.json"
        if not path.exists():
            raise RuntimeError(f"archive disappeared before freeze: {path}")
        archive_files.append({
            "date": day,
            "path": str(path.relative_to(ROOT)),
            "sha256": sha256_path(path),
        })
    locked_cores = []
    for relative in ("tmp_screening_v5.2.py", "tmp_screening_v6.2.py"):
        path = ROOT / relative
        locked_cores.append({
            "path": relative,
            "sha256": sha256_path(path),
        })
    frozen = {
        "schema_version": 1,
        "created_at": datetime.now().astimezone().isoformat(),
        "purpose": "reproduce the 60-session early-observation event audit without remote data",
        "archive_files": archive_files,
        "locked_cores": locked_cores,
        "event_rows_sha256": canonical_sha256(events),
        "event_rows_mainboard": events,
        "expected_coverage": {
            key: payload["coverage"][key]
            for key in (
                "archive_dates", "complete_archive_days", "event_rows_mainboard",
                "development_rows", "holdout_rows",
            )
        },
        "expected_results": payload["results"],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(frozen, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(output)
    return frozen


def validate_frozen_replay(path: Path, *, verify_sources: bool = True) -> dict:
    frozen = json.loads(path.read_text(encoding="utf-8"))
    events = list(frozen.get("event_rows_mainboard") or [])
    errors = []
    actual_event_hash = canonical_sha256(events)
    if actual_event_hash != frozen.get("event_rows_sha256"):
        errors.append("frozen_event_hash_mismatch")
    if verify_sources:
        for item in frozen.get("archive_files") or []:
            source = ROOT / item["path"]
            if not source.exists() or sha256_path(source) != item["sha256"]:
                errors.append(f"archive_hash_mismatch:{item['date']}")
        for item in frozen.get("locked_cores") or []:
            source = ROOT / item["path"]
            if not source.exists() or sha256_path(source) != item["sha256"]:
                errors.append(f"locked_core_hash_mismatch:{item['path']}")
    # Never trust frozen variant booleans. Recompute every rule from the frozen
    # gate evidence using the currently checked-in classifier. This makes a
    # rule change visible as a deterministic metrics mismatch.
    recomputed_events = [
        {**row, "variants": variant_flags(row["gates"])} for row in events
    ]
    development, holdout = split_rows(recomputed_events)
    expected = frozen.get("expected_results") or {}
    actual = {
        variant: {
            "full": metric(recomputed_events, variant),
            "development": metric(development, variant),
            "holdout": metric(holdout, variant),
        }
        for variant in expected
    }
    if canonical_sha256(actual) != canonical_sha256(expected):
        errors.append("recomputed_metrics_mismatch")
    coverage = frozen.get("expected_coverage") or {}
    if len(recomputed_events) != int(coverage.get("event_rows_mainboard") or -1):
        errors.append("event_row_count_mismatch")
    if len(development) != int(coverage.get("development_rows") or -1):
        errors.append("development_row_count_mismatch")
    if len(holdout) != int(coverage.get("holdout_rows") or -1):
        errors.append("holdout_row_count_mismatch")
    return {
        "passed": not errors,
        "errors": errors,
        "frozen_file": str(path),
        "event_rows_mainboard": len(recomputed_events),
        "development_rows": len(development),
        "holdout_rows": len(holdout),
        "event_rows_sha256": actual_event_hash,
        "source_hashes_verified": verify_sources,
        "results": actual,
    }


def fmt_pct(value) -> str:
    return "—" if value is None else f"{float(value) * 100:.1f}%"


def write_report(payload: Mapping) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    coverage = payload["coverage"]
    lines = [
        "# 珍宝岛提前发现能力审计",
        "",
        f"完整前100快照：{coverage['complete_archive_days']}个交易日；"
        f"主板事件样本：{coverage['event_rows_mainboard']}。",
        "",
        "信号在D日收盘形成，最早D+1执行；未来5日最高价达到+5%定义为潜在启动股。",
        "",
        "| 规则 | 留出集信号 | 3日上涨率 | 3日≥3% | 5日上涨率 | 5日≥5% | 启动股召回 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, result in payload["results"].items():
        item = result["holdout"]
        lines.append(
            f"| {name} | {item['signals']} | {fmt_pct(item['three_day_win_rate'])} | "
            f"{fmt_pct(item['three_day_3pct_rate'])} | {fmt_pct(item['five_day_win_rate'])} | "
            f"{fmt_pct(item['five_day_5pct_rate'])} | {fmt_pct(item['winner5_recall'])} |"
        )
    lines += ["", "## 高收益但被基线漏掉的样本", ""]
    for row in payload["top_baseline_misses"][:20]:
        failed = "/".join(key for key in ("A", "low", "B", "CH") if not row["gates"][key])
        lines.append(
            f"- {row['signal_date']} {row['code']}：未来5日最大+{row['outcome']['mfe_5d']:.2f}%，"
            f"失败门={failed}，评分={row['gates']['scores']}，MA20={row['gates']['pma20']:+.2f}%"
        )
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="ZB/AB early-discovery gate ablation audit")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--freeze-output", type=Path)
    parser.add_argument("--replay-frozen", type=Path)
    parser.add_argument("--skip-source-hashes", action="store_true")
    args = parser.parse_args()
    if args.replay_frozen:
        result = validate_frozen_replay(
            args.replay_frozen, verify_sources=not args.skip_source_hashes,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["passed"] else 1
    payload = run(args.days, include_events=bool(args.freeze_output))
    if args.freeze_output:
        write_frozen_replay(payload, args.freeze_output)
    if not args.dry_run:
        write_report(payload)
    print(json.dumps({
        "coverage": payload["coverage"],
        "holdout": {name: value["holdout"] for name, value in payload["results"].items()},
        "output": None if args.dry_run else str(OUTPUT),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
