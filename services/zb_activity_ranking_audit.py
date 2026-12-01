# -*- coding: utf-8 -*-
"""Frozen-event audit for turnover activity ranking.

The selected candidate sets are held constant.  This audit only compares the
old and new ordering inside formal-AB and early-observation lanes, using data
available at each signal-day close.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import statistics
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.l2_pg import fetchall_dict
from core.zb_activity_ranking import (
    activity_evidence,
    apply_activity_ranking,
    confirmed_activity_adjustment,
)
from core.zb_early_observation import classify_early_observation


FROZEN = ROOT / "data" / "strategy_replay" / "frozen" / "zb_early_observation_60d_20260807.json"
OUTPUT = ROOT / "data" / "strategy_replay" / "zb_activity_ranking_audit.json"


def load_turnover(events: list[dict]) -> dict[str, list[dict]]:
    codes = sorted({row["code"] for row in events})
    first = min(row["signal_date"] for row in events)
    last = max(row["signal_date"] for row in events)
    rows = fetchall_dict(
        """SELECT code,trade_date,turnover_rate
           FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date BETWEEN (%s::date - INTERVAL '100 days') AND %s::date
             AND completeness_status='COMPLETE'
             AND turnover_rate IS NOT NULL AND turnover_rate>0
           ORDER BY code,trade_date""",
        (codes, datetime.strptime(first, "%Y%m%d").date(),
         datetime.strptime(last, "%Y%m%d").date()),
    )
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["code"]].append(row)
    return dict(grouped)


def old_ranking(row: dict, lane: str) -> float:
    gates = row["gates"]
    scores = [float(value) for value in gates["scores"]]
    score = scores[-1]
    gain = scores[-1] - scores[-3]
    expanded_penalty = 5.0 if abs(float(gates["pma20"])) > 5.0 else 0.0
    if lane == "formal_ab":
        # Formal history stores only three net values; count positive B days.
        # The frozen gate rows do not retain the individual series, therefore
        # the constant passed-B contribution is used for within-lane ordering.
        return score + gain + 10.0 - expanded_penalty
    pass_count = sum(bool(gates[name]) for name in ("A", "low", "B", "CH"))
    current_turn = scores[-1] - scores[-2] >= 5.0
    return score + gain + pass_count * 5.0 + (3.0 if current_turn else 0.0) - expanded_penalty


def selected(row: dict, lane: str) -> bool:
    gates = row["gates"]
    if lane == "formal_ab":
        return bool(gates["score_ok"] and all(gates[name] for name in ("A", "low", "B", "CH")))
    return classify_early_observation({**gates, "evidence_complete": True}) is not None


def metric(rows: list[dict]) -> dict:
    def values(key):
        return [float(row["outcome"][key]) for row in rows if key in row["outcome"]]
    ret3, ret5, mae = values("ret_3d"), values("ret_5d"), values("mae_5d")
    return {
        "signals": len(rows),
        "active_days": len({row["signal_date"] for row in rows}),
        "three_day_samples": len(ret3),
        "three_day_win_rate": sum(value > 0 for value in ret3) / len(ret3) if ret3 else None,
        "three_day_mean": statistics.fmean(ret3) if ret3 else None,
        "five_day_samples": len(ret5),
        "five_day_win_rate": sum(value > 0 for value in ret5) / len(ret5) if ret5 else None,
        "five_day_mean": statistics.fmean(ret5) if ret5 else None,
        "mean_mae_5d": statistics.fmean(mae) if mae else None,
    }


def top_by_day(rows: list[dict], key: str, top: int) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["signal_date"]].append(row)
    selected_rows = []
    for day_rows in grouped.values():
        selected_rows.extend(sorted(day_rows, key=lambda row: (-row[key], row["code"]))[:top])
    return selected_rows


def chronological_split(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    dates = sorted({row["signal_date"] for row in rows})
    cut = max(1, int(len(dates) * 0.7))
    development = set(dates[:cut])
    return (
        [row for row in rows if row["signal_date"] in development],
        [row for row in rows if row["signal_date"] not in development],
    )


def variant_rank(row: dict, variant: str) -> float:
    """Predeclared small ablation set; no arbitrary threshold search."""
    raw = row["raw_activity_evidence"]
    gates = row["gates"]
    dual_flow = bool(gates["B"] and gates["CH"])
    healthy = float(raw.get("activity_bonus") or 0) > 0
    risk = bool(raw.get("turnover_risk"))
    score = float(row["old_ranking"])
    if variant == "dual_flow_bonus_1" and dual_flow and healthy:
        score += min(1.0, float(raw["activity_bonus"]))
    elif variant == "risk_only_2" and risk:
        score -= 2.0
    elif variant == "dual1_plus_risk2":
        if dual_flow and healthy:
            score += min(1.0, float(raw["activity_bonus"]))
        if risk:
            score -= 2.0
    return round(score, 4)


def run(path: Path, top: int = 3) -> dict:
    frozen = json.loads(path.read_text(encoding="utf-8"))
    events = list(frozen.get("event_rows_mainboard") or [])
    turnover = load_turnover(events)
    result = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "frozen_file": str(path),
        "event_rows": len(events),
        "top_per_day": top,
        "candidate_membership_changed": False,
        "method": "same candidates; signal-day-close turnover only; compare old/new ranking",
        "lanes": {},
    }
    for lane in ("formal_ab", "early_observation"):
        lane_rows = []
        for row in events:
            if not selected(row, lane):
                continue
            signal_day = datetime.strptime(row["signal_date"], "%Y%m%d").date()
            gates = row["gates"]
            raw_evidence = activity_evidence(
                turnover.get(row["code"], []), signal_date=signal_day,
                pma20=float(gates["pma20"]), pct_chg=float(gates["pct_chg"]),
            )
            evidence = confirmed_activity_adjustment(
                raw_evidence, b_passed=bool(gates["B"]),
                ch_passed=bool(gates["CH"]),
            )
            old = old_ranking(row, lane)
            event = {
                **row, "old_ranking": old,
                "new_ranking": apply_activity_ranking(old, evidence),
                "activity_evidence": evidence,
                "raw_activity_evidence": raw_evidence,
            }
            for variant in (
                "dual_flow_bonus_1", "risk_only_2", "dual1_plus_risk2",
            ):
                event[variant] = variant_rank(event, variant)
            lane_rows.append(event)
        old_top = top_by_day(lane_rows, "old_ranking", top)
        new_top = top_by_day(lane_rows, "new_ranking", top)
        development, holdout = chronological_split(lane_rows)
        old_development = top_by_day(development, "old_ranking", top)
        new_development = top_by_day(development, "new_ranking", top)
        old_holdout = top_by_day(holdout, "old_ranking", top)
        new_holdout = top_by_day(holdout, "new_ranking", top)
        result["lanes"][lane] = {
            "candidate_count": len(lane_rows),
            "activity_available": sum(row["activity_evidence"]["available"] for row in lane_rows),
            "turnover_risk_count": sum(row["activity_evidence"]["turnover_risk"] for row in lane_rows),
            "old_top": metric(old_top),
            "new_top": metric(new_top),
            "development": {
                "old_top": metric(old_development),
                "new_top": metric(new_development),
            },
            "holdout": {
                "old_top": metric(old_holdout),
                "new_top": metric(new_holdout),
            },
            "top_membership_changes": len(
                {(row["signal_date"], row["code"]) for row in old_top}
                ^ {(row["signal_date"], row["code"]) for row in new_top}
            ) // 2,
            "ablation": {},
        }
        for variant in (
            "dual_flow_bonus_1", "risk_only_2", "dual1_plus_risk2",
        ):
            result["lanes"][lane]["ablation"][variant] = {
                "full": metric(top_by_day(lane_rows, variant, top)),
                "development": metric(top_by_day(development, variant, top)),
                "holdout": metric(top_by_day(holdout, variant, top)),
            }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit ZB activity-only ordering")
    parser.add_argument("--frozen", type=Path, default=FROZEN)
    parser.add_argument("--top", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    payload = run(args.frozen, max(1, args.top))
    if not args.dry_run:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        temporary = OUTPUT.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(OUTPUT)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
