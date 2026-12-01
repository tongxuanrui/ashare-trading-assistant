# -*- coding: utf-8 -*-
"""Walk-forward audit of stock-specific MA20 gates for the ZB/AB scanner.

Only the low-position gate is changed.  A/B/CH and score rules stay identical
to the formal scanner.  Each stock's band is calculated from that stock's
earlier archived pma20 observations; no future observation or outcome is used.
This module is an offline audit and never imports or edits V5.2/V6.2.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import statistics
from typing import Mapping, Sequence

from services.zb_early_discovery_audit import (
    ROOT,
    bare,
    event_outcome,
    gate_state,
    is_tradeable_mainboard,
    load_archives,
    load_ch_features,
    load_market,
    market_calendar,
)
from core.tushare_proxy import get_proxy


OUTPUT = ROOT / "data" / "strategy_replay" / "zb_adaptive_ma20_audit.json"
REPORT = OUTPUT.with_suffix(".md")


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        raise ValueError("percentile requires values")
    if len(ordered) == 1:
        return ordered[0]
    position = max(0.0, min(1.0, float(q))) * (len(ordered) - 1)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def stock_band(history: Sequence[float], lower_q: float, upper_q: float,
               min_history: int = 10) -> tuple[float, float, bool]:
    """Return a conservative stock-specific band or the formal fallback."""
    clean = [float(value) for value in history if -100 < float(value) < 100]
    if len(clean) < min_history:
        return -5.0, 5.0, False
    lower = percentile(clean, lower_q)
    upper = percentile(clean, upper_q)
    # Preserve the meaning of "low position": wider downside tolerance may be
    # stock-specific, while the chase ceiling is never allowed above +10%.
    lower = max(-20.0, min(-3.0, lower))
    upper = min(10.0, max(2.0, upper))
    if lower >= upper:
        return -5.0, 5.0, False
    return lower, upper, True


def stock_symmetric_band(history: Sequence[float], multiplier: float,
                         min_history: int = 10) -> tuple[float, float, bool]:
    """Leakage-free version of the existing v2 mean-absolute-deviation idea."""
    clean = [float(value) for value in history if -100 < float(value) < 100]
    if len(clean) < min_history:
        return -5.0, 5.0, False
    limit = statistics.fmean(abs(value) for value in clean) * float(multiplier)
    limit = max(2.0, min(12.0, limit))
    return -limit, limit, True


def audit_metric(rows: Sequence[Mapping], key: str) -> dict:
    selected = [row for row in rows if row["variants"].get(key)]
    complete3 = [row for row in selected if "ret_3d" in row["outcome"]]
    complete5 = [row for row in selected if "ret_5d" in row["outcome"]]
    eligible_winners = [
        row for row in rows
        if row["eligible_without_low"] and row["outcome"].get("mfe_5d", -999) >= 5
    ]
    all_winners = [row for row in rows if row["outcome"].get("mfe_5d", -999) >= 5]
    captured_eligible = [row for row in eligible_winners if row["variants"].get(key)]
    captured_all = [row for row in all_winners if row["variants"].get(key)]

    def mean(items, field):
        values = [float(row["outcome"][field]) for row in items if field in row["outcome"]]
        return statistics.fmean(values) if values else None

    def rate(items, predicate):
        return sum(predicate(row) for row in items) / len(items) if items else None

    return {
        "signals": len(selected),
        "active_days": len({row["signal_date"] for row in selected}),
        "personalized_signals": sum(bool(row.get("personalized")) for row in selected),
        "three_day_samples": len(complete3),
        "three_day_win_rate": rate(complete3, lambda row: row["outcome"]["ret_3d"] > 0),
        "three_day_mean": mean(complete3, "ret_3d"),
        "five_day_samples": len(complete5),
        "five_day_win_rate": rate(complete5, lambda row: row["outcome"]["ret_5d"] > 0),
        "five_day_mean": mean(complete5, "ret_5d"),
        "five_day_mfe5_precision": rate(
            selected, lambda row: row["outcome"].get("mfe_5d", -999) >= 5
        ),
        "eligible_winner_population": len(eligible_winners),
        "eligible_winner_captured": len(captured_eligible),
        "eligible_winner_recall": (
            len(captured_eligible) / len(eligible_winners) if eligible_winners else None
        ),
        "all_winner_population": len(all_winners),
        "all_winner_recall": len(captured_all) / len(all_winners) if all_winners else None,
        "mean_mae_5d": mean(selected, "mae_5d"),
    }


def build_rows(days: int, *, include_context: bool = False):
    dates, scores, universes = load_archives(days)
    if len(dates) < 30:
        raise RuntimeError(f"fewer than 30 complete front-100 archives: {len(dates)}")
    pro = get_proxy()
    calendar = market_calendar(pro, dates[0], datetime.now().strftime("%Y%m%d"))
    codes = set().union(*(universes[day] for day in dates))
    prices, moneyflow = load_market(pro, calendar, codes)
    ch = load_ch_features(codes, dates[0], calendar[-1])
    date_position = {day: index for index, day in enumerate(calendar)}
    histories: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for day in dates:
        for code in universes[day]:
            raw = scores[(code, day)].get("pma20")
            if raw is not None:
                histories[code].append((day, float(raw)))

    rows: list[dict] = []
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
            if not is_tradeable_mainboard(code):
                continue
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
            prior = [value for prior_day, value in histories[code] if prior_day < day]
            rows.append({
                "signal_date": day,
                "code": code,
                "gates": gates,
                "prior_pma20": prior[-40:],
                "eligible_without_low": bool(
                    gates["score_ok"] and gates["A"] and gates["B"] and gates["CH"]
                ),
                "outcome": outcome,
            })
    coverage = {
        "archive_dates": dates,
        "complete_archive_days": len(dates),
        "event_rows_mainboard": len(rows),
        "data_failures": dict(failures),
    }
    if include_context:
        return rows, coverage, {
            "calendar": calendar,
            "prices": prices,
        }
    return rows, coverage


def chronological_split(rows: Sequence[Mapping]) -> tuple[list, list, str]:
    dates = sorted({row["signal_date"] for row in rows})
    cut = max(1, int(len(dates) * 0.7))
    boundary = dates[cut]
    return (
        [dict(row) for row in rows if row["signal_date"] < boundary],
        [dict(row) for row in rows if row["signal_date"] >= boundary],
        boundary,
    )


def apply_variant(rows: Sequence[dict], key: str, lower_q: float | None = None,
                  upper_q: float | None = None, *, model: str = "quantile",
                  multiplier: float | None = None,
                  fixed_limit: float | None = None) -> list[dict]:
    result = []
    for original in rows:
        row = dict(original)
        gates = row["gates"]
        if model == "fixed_band":
            limit = float(fixed_limit)
            lower, upper, personalized = -limit, limit, False
        elif model == "symmetric_mean_abs":
            lower, upper, personalized = stock_symmetric_band(
                row["prior_pma20"], float(multiplier)
            )
        elif lower_q is None:
            lower, upper, personalized = -5.0, 5.0, False
        else:
            lower, upper, personalized = stock_band(
                row["prior_pma20"], lower_q, float(upper_q)
            )
        low = lower <= gates["pma20"] <= upper and gates["pct_chg"] <= 5.0
        row["band"] = {"lower": lower, "upper": upper}
        row["personalized"] = personalized
        row["variants"] = {key: bool(row["eligible_without_low"] and low)}
        result.append(row)
    return result


def acceptable(candidate: Mapping, baseline: Mapping) -> bool:
    """Development-only guardrails before recall optimization."""
    if candidate["five_day_samples"] < max(10, baseline["five_day_samples"]):
        return False
    if candidate["five_day_mean"] is None or baseline["five_day_mean"] is None:
        return False
    if candidate["five_day_mean"] < baseline["five_day_mean"] - 0.25:
        return False
    if candidate["five_day_win_rate"] < baseline["five_day_win_rate"] - 0.05:
        return False
    if candidate["mean_mae_5d"] < baseline["mean_mae_5d"] - 0.75:
        return False
    return True


def run(days: int = 60) -> dict:
    rows, coverage = build_rows(days)
    development, holdout, boundary = chronological_split(rows)
    baseline_dev_rows = apply_variant(development, "fixed_5")
    baseline_hold_rows = apply_variant(holdout, "fixed_5")
    baseline_full_rows = apply_variant(rows, "fixed_5")
    baseline = {
        "development": audit_metric(baseline_dev_rows, "fixed_5"),
        "holdout": audit_metric(baseline_hold_rows, "fixed_5"),
        "full": audit_metric(baseline_full_rows, "fixed_5"),
    }

    grid = []
    for lower_q in (0.05, 0.10, 0.20, 0.30):
        for upper_q in (0.60, 0.70, 0.80, 0.90):
            key = f"stock_q{int(lower_q*100):02d}_q{int(upper_q*100):02d}"
            dev_rows = apply_variant(development, key, lower_q, upper_q)
            dev_metric = audit_metric(dev_rows, key)
            grid.append({
                "key": key,
                "lower_q": lower_q,
                "upper_q": upper_q,
                "model": "quantile",
                "development": dev_metric,
                "acceptable": acceptable(dev_metric, baseline["development"]),
            })
    for multiplier in (1.00, 1.25, 1.50, 1.75, 2.00):
        key = f"stock_mean_abs_x{multiplier:.2f}"
        dev_rows = apply_variant(
            development, key, model="symmetric_mean_abs", multiplier=multiplier
        )
        dev_metric = audit_metric(dev_rows, key)
        grid.append({
            "key": key,
            "model": "symmetric_mean_abs",
            "multiplier": multiplier,
            "development": dev_metric,
            "acceptable": acceptable(dev_metric, baseline["development"]),
        })
    acceptable_grid = [item for item in grid if item["acceptable"]]
    ranked = sorted(
        acceptable_grid or grid,
        key=lambda item: (
            item["development"]["eligible_winner_recall"] or -1,
            item["development"]["five_day_mean"] or -999,
            item["development"]["five_day_mfe5_precision"] or -1,
        ),
        reverse=True,
    )
    selected = ranked[0]
    key = selected["key"]
    selected_hold_rows = apply_variant(
        holdout, key, selected.get("lower_q"), selected.get("upper_q"),
        model=selected["model"], multiplier=selected.get("multiplier"),
    )
    selected_full_rows = apply_variant(
        rows, key, selected.get("lower_q"), selected.get("upper_q"),
        model=selected["model"], multiplier=selected.get("multiplier"),
    )
    selected_result = {
        "key": key,
        "model": selected["model"],
        "lower_q": selected.get("lower_q"),
        "upper_q": selected.get("upper_q"),
        "multiplier": selected.get("multiplier"),
        "development_acceptable": selected["acceptable"],
        "development": selected["development"],
        "holdout": audit_metric(selected_hold_rows, key),
        "full": audit_metric(selected_full_rows, key),
    }
    newly_recovered = [
        {
            "signal_date": row["signal_date"],
            "code": row["code"],
            "pma20": row["gates"]["pma20"],
            "band": row["band"],
            "ret_3d": row["outcome"].get("ret_3d"),
            "ret_5d": row["outcome"].get("ret_5d"),
            "mfe_5d": row["outcome"].get("mfe_5d"),
            "mae_5d": row["outcome"].get("mae_5d"),
        }
        for row, fixed in zip(selected_hold_rows, baseline_hold_rows)
        if row["variants"][key] and not fixed["variants"]["fixed_5"]
    ]
    newly_recovered.sort(key=lambda item: -float(item["mfe_5d"] or -999))
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "method": {
            "changed_gate": "low-position MA20 only; A/B/CH/score unchanged",
            "band_source": "each stock's prior 40 archived pma20 observations",
            "fallback": "fixed [-5%, +5%] when fewer than 10 prior observations",
            "bounds": "adaptive lower clipped to [-20%,-3%], upper to [+2%,+10%]",
            "selection": "quantile pair selected on chronological 70% development only",
            "holdout_is_untouched": True,
            "future_data_in_threshold": False,
            "signal_time": "D close; outcomes D+1 through D+5",
        },
        "coverage": {**coverage, "holdout_boundary": boundary},
        "baseline_fixed_5": baseline,
        "selected_adaptive": selected_result,
        "development_grid": grid,
        "holdout_newly_recovered": newly_recovered,
    }


def pct(value, scaled: bool = True) -> str:
    if value is None:
        return "—"
    return f"{float(value) * (100 if scaled else 1):.2f}%"


def write_report(payload: Mapping) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    base = payload["baseline_fixed_5"]
    adaptive = payload["selected_adaptive"]
    lines = [
        "# 珍宝岛逐股自适应MA20阈值回测",
        "",
        "本报告只改变低位门。A、B、CH、V5.2分数及趋势条件完全不变。",
        "阈值只使用信号日前该股票自己的历史pma20，开发集选参，验证集完全隔离。",
        "",
        f"- 完整快照：{payload['coverage']['complete_archive_days']}个交易日",
        f"- 主板事件样本：{payload['coverage']['event_rows_mainboard']}",
        f"- 验证集起点：{payload['coverage']['holdout_boundary']}",
        f"- 入选方案：{adaptive['key']}",
        "",
        "## 验证集结果",
        "",
        "| 低位门 | 信号数 | 3日胜率 | 3日均值 | 5日胜率 | 5日均值 | 条件内上涨股召回率 | 5日MFE≥5%精度 | MAE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, result in (
        ("固定±5%", base["holdout"]),
        ("逐股自适应", adaptive["holdout"]),
    ):
        lines.append(
            f"| {label} | {result['signals']} | {pct(result['three_day_win_rate'])} | "
            f"{pct(result['three_day_mean'], False)} | {pct(result['five_day_win_rate'])} | "
            f"{pct(result['five_day_mean'], False)} | {pct(result['eligible_winner_recall'])} | "
            f"{pct(result['five_day_mfe5_precision'])} | {pct(result['mean_mae_5d'], False)} |"
        )
    lines += ["", "## 验证集新增找回样本", ""]
    if not payload["holdout_newly_recovered"]:
        lines.append("- 没有新增样本。")
    for row in payload["holdout_newly_recovered"]:
        lines.append(
            f"- {row['signal_date']} {row['code']}：pma20={row['pma20']:+.2f}%，"
            f"个股区间[{row['band']['lower']:+.2f}%, {row['band']['upper']:+.2f}%]，"
            f"3日={pct(row['ret_3d'], False)}，5日={pct(row['ret_5d'], False)}，"
            f"5日最高={pct(row['mfe_5d'], False)}，MAE={pct(row['mae_5d'], False)}"
        )
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Per-stock adaptive MA20 ZB audit")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    payload = run(args.days)
    if not args.dry_run:
        write_report(payload)
    print(json.dumps({
        "coverage": payload["coverage"],
        "baseline_holdout": payload["baseline_fixed_5"]["holdout"],
        "selected_adaptive": payload["selected_adaptive"],
        "newly_recovered": payload["holdout_newly_recovered"],
        "output": None if args.dry_run else str(OUTPUT),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
