# -*- coding: utf-8 -*-
"""Analysis trail pipeline backed exclusively by PostgreSQL."""
from __future__ import annotations

import json

from core.l2_pg import connection


def ensure_trail_table() -> None:
    # The schema is managed by sql/create_core_business_pg.sql.
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM analysis_trail LIMIT 1")


def record_analysis_trail(
    code,
    name,
    v5_result,
    heuristic_verdict=None,
    hermes_verdict=None,
    orch_result=None,
):
    v5_score = int(v5_result.get("score", 0))
    v5_tags = (
        "GREEN" if v5_score >= 75
        else ("WATCH" if v5_score >= 60 else "SKIP")
    )
    he = heuristic_verdict or {}
    hermes = hermes_verdict or {}
    orch = orch_result or {}
    he_enabled = bool(heuristic_verdict)
    he_observe = bool(he.get("observe_only", True))
    he_vetoed = ",".join(he.get("vetoed_by", []))
    he_flags = ",".join(
        item.get("label", "") for item in he.get("flags", [])
    )
    priority_delta = int(he.get("priority_delta", 0))
    hermes_done = bool(hermes_verdict)
    hermes_conclusion = hermes.get("conclusion", "")
    orch_done = bool(orch_result)

    notes = [f"[v5.2] {v5_tags} {v5_score}分"]
    if he_vetoed:
        notes.append(f"[heuristic] VETO:{he_vetoed}")
    elif he_flags:
        notes.append(f"[heuristic] {he_flags}")
    if orch_done:
        notes.append(
            f"[orch] sup={orch.get('chip_support', 0)} "
            f"res={orch.get('chip_resist', 0)} "
            f"{orch.get('consensus', '')}"
        )
    notes.append(
        f"[Hermes] {hermes_conclusion}"
        if hermes_done else "[Hermes] 未调用"
    )

    final_action = v5_tags
    if he_vetoed and not he_observe:
        final_action = "BLOCKED"
    elif hermes_done and "否决" in hermes_conclusion:
        final_action = "BLOCKED"
    elif v5_score >= 75:
        final_action = "RECOMMEND"

    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO analysis_trail(
                  ts,stock_code,stock_name,v5_raw_json,v5_score,v5_tags,
                  orch_done,orch_support,orch_resist,orch_method,
                  orch_consensus,he_enabled,he_observe,he_verdict_json,
                  he_vetoed,he_flags,he_priority_delta,hermes_done,
                  hermes_verdict,hermes_confidence,final_score,
                  final_action,final_notes,pipeline_version
                )
                VALUES(
                  now(),%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                  %s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,'2.1'
                )
                RETURNING id
                """,
                (
                    code, name,
                    json.dumps(v5_result, ensure_ascii=False, default=str),
                    v5_score, v5_tags, orch_done,
                    orch.get("chip_support", 0),
                    orch.get("chip_resist", 0),
                    orch.get("chip_method", ""),
                    orch.get("consensus", ""),
                    he_enabled, he_observe,
                    json.dumps(he, ensure_ascii=False, default=str),
                    he_vetoed, he_flags, priority_delta, hermes_done,
                    hermes_conclusion, int(hermes.get("confidence", 0)),
                    v5_score + priority_delta, final_action,
                    " | ".join(notes),
                ),
            )
            return cur.fetchone()[0]


def update_hermes(trail_id, hermes_verdict):
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE analysis_trail
                SET hermes_done=true,hermes_verdict=%s,hermes_confidence=%s
                WHERE id=%s
                """,
                (
                    hermes_verdict.get("conclusion", ""),
                    hermes_verdict.get("confidence", 0),
                    trail_id,
                ),
            )


def run_full_trail(
    code, name, v5_result, observe_only=True, hermes_result=None
):
    from core.evolution_switch import (
        is_heuristic_enabled,
        is_orchestrator_enabled,
    )

    orch_result = None
    if is_orchestrator_enabled():
        try:
            from core.t_orchestrator.orchestrator import aggregate
            orch_result = aggregate(code, v5_result.get("close", 0))
        except Exception:
            pass
    heuristic = None
    if is_heuristic_enabled():
        try:
            from core.heuristic_engine.context_builder import build_context
            from core.heuristic_engine.engine import evaluate
            ctx = build_context(code, v5_result.get("close", 0))
            ctx["change_pct"] = v5_result.get(
                "pct_chg", ctx.get("change_pct", 0)
            )
            ctx["amp_5d"] = v5_result.get(
                "amp_5d", ctx.get("amp_5d", 0)
            )
            heuristic = evaluate(ctx, observe_only=observe_only)
        except Exception:
            pass
    trail_id = record_analysis_trail(
        code, name, v5_result, heuristic, hermes_result, orch_result
    )
    return {
        "trail_id": trail_id,
        "v5_score": v5_result.get("score", 0),
        "he_verdict": heuristic,
        "orch": orch_result,
        "hermes": hermes_result,
    }
