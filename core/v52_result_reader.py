# -*- coding: utf-8 -*-
"""读取最后一次通过质量门的 v5.2 正式快照。"""
import json
from datetime import datetime
from pathlib import Path

LATEST = Path("./data/v52_realtime/latest.json")


def read_latest(code=None, top=None, max_age_seconds=180):
    if not LATEST.exists():
        return {"available": False, "reason": "尚无通过质量门的正式快照"}
    data = json.loads(LATEST.read_text(encoding="utf-8"))
    quality = data.get("quality") or {}
    if not quality.get("quality_passed"):
        return {
            "available": False,
            "reason": "最新快照未通过全局质量门",
            "quality": quality,
        }
    completed = datetime.fromisoformat(data["completed_at"])
    age = (datetime.now().astimezone()-completed).total_seconds()
    per_code = quality.get("per_code") or {}
    results = [
        result
        for result in data.get("results", [])
        if bool(
            (
                per_code.get(
                    str(result.get("code", "")).split(".")[0]
                )
                or {}
            ).get("passed")
        )
    ]
    if code:
        b = str(code).split(".")[0]
        results = [r for r in results if str(r.get("code", "")).split(".")[0] == b]
    elif top:
        results = results[:int(top)]
    return {"available": True, "fresh": age <= max_age_seconds,
            "age_seconds": round(age, 1), "completed_at": data["completed_at"],
            "pool_version": data["pool_version"], "quality": quality,
            "results": results}
