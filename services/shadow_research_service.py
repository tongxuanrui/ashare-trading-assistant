# -*- coding: utf-8 -*-
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
from core.job_health import job_run
from core.shadow_research import build_shadow_report

if __name__ == "__main__":
    with job_run("shadow_research") as state:
        result = build_shadow_report()
        state["output_count"] = result["groups"]["all"]["samples"]
        state["artifact"] = str(ROOT / "data" / "research" / "shadow_metrics.json")
    print(json.dumps(result, ensure_ascii=False))

