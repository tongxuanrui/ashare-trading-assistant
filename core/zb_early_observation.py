# -*- coding: utf-8 -*-
"""Research-backed early-observation lane around the formal AB scanner.

This module never changes the V5.2/V6.2 engines or the authoritative AB
publication.  It only labels near-AB evidence for observation on the next
session.  A label is not an entry signal.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
from typing import Mapping, Sequence

from core.channel_b_scanner import (
    EXPANDED_POSITION_RANK_PENALTY,
    bare_code,
    collect_moneyflow,
    improving_moneyflow,
    load_daily_score_history,
    load_v52_snapshot,
    merge_current_score,
    position_tier,
    recent_trade_dates,
    snapshot_code_quality_passed,
    snapshot_path_for_date,
    stable_score_trend,
)
from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy


MIN_SCORE = 60.0
TURN_MIN_POINTS = 5.0
GATE_NAMES = ("A", "low", "B", "CH")
ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "data" / "strategy_replay"
POLICY_PATH = ROOT / "config" / "zb_early_observation_policy.json"
VALID_MODES = {"off", "shadow", "enforce"}


def load_observation_policy(path: Path | None = None) -> dict:
    """Load the optional lane policy; malformed policy fails closed to off."""
    policy_path = path or POLICY_PATH
    default = {
        "mode": "shadow",
        "reason": "default_shadow_until_frozen_replay_is_independently_verified",
    }
    if not policy_path.exists():
        return default
    try:
        payload = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"mode": "off", "reason": "policy_unreadable"}
    mode = str(payload.get("mode") or "").strip().lower()
    if mode not in VALID_MODES:
        return {"mode": "off", "reason": "invalid_policy_mode"}
    return {**payload, "mode": mode}


def classify_early_observation(evidence: Mapping) -> dict | None:
    """Classify one complete daily gate state without weakening formal AB.

    Two audited observation paths are allowed:
    * exactly three of the four formal gates pass;
    * the latest V5.2 score turns up by at least five points while position is
      valid and either B or CH confirms flow.

    Four-of-four rows are intentionally excluded because they belong to the
    authoritative AB publication.  Missing evidence fails closed.
    """
    if not bool(evidence.get("evidence_complete")):
        return None
    scores = [float(value) for value in evidence.get("scores") or []]
    if len(scores) < 3 or scores[-1] < MIN_SCORE:
        return None
    gates = {name: bool(evidence.get(name)) for name in GATE_NAMES}
    # The observation lane broadens evidence timing, not price risk.  A row
    # outside the audited +/-10% band or above the same-day chase limit must
    # never be rescued merely because the other three gates pass.
    if not gates["low"]:
        return None
    pass_count = sum(gates.values())
    if pass_count == len(GATE_NAMES):
        return None
    current_turn = scores[-1] - scores[-2] >= TURN_MIN_POINTS
    near_ab = pass_count == 3 and (gates["A"] or current_turn)
    turn_plus_flow = (
        current_turn
        and gates["low"]
        and (gates["B"] or gates["CH"])
    )
    if not near_ab and not turn_plus_flow:
        return None
    path = "near_ab_3of4" if near_ab else "turn_plus_flow"
    return {
        "path": path,
        "gate_pass_count": pass_count,
        "passed_gates": [name for name in GATE_NAMES if gates[name]],
        "missing_gates": [name for name in GATE_NAMES if not gates[name]],
        "current_turn": current_turn,
        "turn_points": round(scores[-1] - scores[-2], 2),
        "formal_ab": False,
    }


def load_pg_ch_flow(codes: Sequence[str], dates: Sequence[str]) -> dict[str, dict]:
    """Read ClickHouse-derived per-stock daily features from PostgreSQL."""
    normalized = sorted({bare_code(code) for code in codes if bare_code(code)})
    if not normalized or not dates:
        return {}
    iso_dates = [
        datetime.strptime(value.replace("-", ""), "%Y%m%d").date()
        for value in dates
    ]
    rows = fetchall_dict(
        """SELECT code,trade_date,super_net_1m,completeness_status
           FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date BETWEEN %s AND %s""",
        (normalized, min(iso_dates), max(iso_dates)),
    )
    output: dict[str, dict] = {}
    for row in rows:
        code = bare_code(row.get("code"))
        day = row["trade_date"].strftime("%Y%m%d")
        output.setdefault(code, {})[day] = {
            "net": float(row.get("super_net_1m") or 0),
            "complete": row.get("completeness_status") == "COMPLETE",
        }
    return output


def evaluate_pg_ch_flow(days: Mapping[str, Mapping], dates: Sequence[str]) -> dict:
    complete = all(
        day in days and bool((days.get(day) or {}).get("complete"))
        for day in dates
    )
    if not complete:
        return {"passed": False, "complete": False, "reason": "CH日特征不完整"}
    nets = [float(days[day]["net"]) for day in dates]
    positive_days = sum(value > 0 for value in nets)
    total = sum(nets)
    return {
        "passed": total > 0 and positive_days >= 2,
        "complete": True,
        "nets": nets,
        "total": round(total, 2),
        "positive_days": positive_days,
    }


def scan_early_observations(
    *,
    as_of: date,
    pool_pairs: Sequence[tuple[str, str]],
    pro,
    allow_degraded: bool = False,
) -> list[dict]:
    """Return next-session observation rows for a supplied pool universe."""
    dates = recent_trade_dates(pro, as_of=as_of, count=3)
    snapshot = load_v52_snapshot(
        snapshot_path_for_date(dates[-1], locked_pool=False),
        expected_trade_date=dates[-1],
        allow_degraded=allow_degraded,
    )
    pairs = [(bare_code(code), str(name or code)) for code, name in pool_pairs]
    names = dict(pairs)
    codes = [code for code, _ in pairs]
    rows = {
        bare_code(item.get("code")): item
        for item in snapshot.get("results") or []
        if bare_code(item.get("code"))
    }
    histories = load_daily_score_history(codes)
    moneyflow = collect_moneyflow(pro, codes, dates)
    ch_flow = load_pg_ch_flow(codes, dates)
    output = []
    for code in codes:
        current = rows.get(code)
        if not current:
            continue
        if current.get("execution_eligible") is False or current.get("limit_up"):
            continue
        if not allow_degraded and not snapshot_code_quality_passed(snapshot, code):
            continue
        if str(current.get("l2_date") or "").replace("-", "") != dates[-1]:
            continue
        try:
            score = float(current.get("score") or 0)
            pma20 = float(current["pma20"])
            pct = float(current["pct_chg"])
        except (KeyError, TypeError, ValueError):
            continue
        history = merge_current_score(histories.get(code, []), score, dates[-1])
        a = stable_score_trend(history, required_dates=dates)
        b_days = moneyflow.get(code, {})
        b = improving_moneyflow(b_days, dates)
        ch = evaluate_pg_ch_flow(ch_flow.get(code, {}), dates)
        tier = position_tier({"pma20": pma20, "pct_chg": pct})
        b_complete = all(day in b_days for day in dates)
        scores = [float(item["score"]) for item in history[-3:]]
        evidence = {
            "scores": scores,
            "A": bool(a.get("rising")),
            "low": tier is not None,
            "B": bool(b.get("passed")),
            "CH": bool(ch.get("passed")),
            "evidence_complete": b_complete and bool(ch.get("complete")),
        }
        label = classify_early_observation(evidence)
        if label is None:
            continue
        ranking = score + float(a.get("gain") or 0) + label["gate_pass_count"] * 5
        if label["current_turn"]:
            ranking += 3
        if tier == "expanded":
            ranking -= EXPANDED_POSITION_RANK_PENALTY
        output.append({
            **label,
            "code": code,
            "tradeable_mainboard": not code.startswith(("300", "301", "688")),
            "name": names.get(code) or str(current.get("name") or code),
            "signal_date": datetime.strptime(dates[-1], "%Y%m%d").date().isoformat(),
            "score": score,
            "signal_close": float(current.get("close") or 0),
            "score_series": scores,
            "score_dates": dates,
            "pma20": pma20,
            "pct_chg": pct,
            "position_tier": tier,
            "A": evidence["A"],
            "low": evidence["low"],
            "B": evidence["B"],
            "CH": evidence["CH"],
            "moneyflow_nets": list(b.get("nets") or []),
            "moneyflow_total": float(b.get("total") or 0),
            "ch_main_nets": list(ch.get("nets") or []),
            "ch_main_total": float(ch.get("total") or 0),
            "ranking_score": round(ranking, 4),
        })
    output.sort(key=lambda item: (-item["ranking_score"], item["code"]))
    return output


def load_authoritative_pool_pairs() -> list[tuple[str, str]]:
    rows = fetchall_dict(
        """SELECT p.position,p.code,
                  COALESCE(NULLIF(l.name,''),NULLIF(w.name,''),p.code) AS name
           FROM mqtt_subscription_pool p
           LEFT JOIN pool_locked_codes l ON l.code=p.code AND l.enabled
           LEFT JOIN watchlist w ON split_part(w.code,'.',1)=p.code AND w.is_active
           ORDER BY p.position"""
    )
    if len(rows) != 100 or [int(row["position"]) for row in rows] != list(range(1, 101)):
        raise RuntimeError("authoritative MQTT pool is not exactly contiguous 1..100")
    return [(bare_code(row["code"]), str(row.get("name") or row["code"])) for row in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description="珍宝岛3/4门与趋势拐点提前观察层")
    parser.add_argument("--as-of", help="信号日期 YYYY-MM-DD，默认最近可用交易日")
    parser.add_argument("--top", type=int, default=0, help="仅显示前N只；0表示全部")
    parser.add_argument("--allow-degraded", action="store_true")
    args = parser.parse_args()
    as_of = datetime.strptime(args.as_of, "%Y-%m-%d").date() if args.as_of else date.today()
    rows = scan_early_observations(
        as_of=as_of,
        pool_pairs=load_authoritative_pool_pairs(),
        pro=get_proxy(),
        allow_degraded=args.allow_degraded,
    )
    signal_date = rows[0]["signal_date"] if rows else as_of.isoformat()
    payload = {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(),
        "signal_date": signal_date,
        "formal_ab": False,
        "candidate_count": len(rows),
        "candidates": rows,
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output = OUTPUT_DIR / f"zb_early_observation_{signal_date.replace('-', '')}.json"
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, output)
    selected = rows[:args.top] if args.top > 0 else rows
    print(json.dumps({**payload, "candidates": selected, "output": str(output)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
