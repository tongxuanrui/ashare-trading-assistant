# -*- coding: utf-8 -*-
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
from core.job_health import job_run
from core.news_event_store import structure_pending

if __name__ == "__main__":
    with job_run("news_research") as state:
        total = {"examined": 0, "events": 0, "sources": 0, "links": 0, "batches": 0, "status": "success"}
        for _ in range(30):
            batch = structure_pending(limit=2000)
            total["batches"] += 1
            for key in ("examined", "events", "sources", "links"):
                total[key] += int(batch.get(key) or 0)
            if int(batch.get("examined") or 0) < 2000:
                break
        state["output_count"] = total["events"]
        state["stats"] = total
    print(json.dumps(total, ensure_ascii=False))
