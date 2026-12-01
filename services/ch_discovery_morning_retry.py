# -*- coding: utf-8 -*-
"""One-shot 08:30 recovery for the previous trading day's CH discovery."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from core.ch_discovery_store import connect
from core.dynamic_pool_publisher import production_pool_status, restore_fallback_pool
from services.ch_discovery_service import (_is_trade_day, _notify_once_failure, atomic_json,
    load_config, run_once)

HEALTH=ROOT/"data"/"ch_discovery"/"morning_retry_health.json"


def previous_trade_day(today: date) -> date:
    cursor=today-timedelta(days=1)
    for _ in range(15):
        if _is_trade_day(cursor): return cursor
        cursor-=timedelta(days=1)
    raise RuntimeError("cannot resolve previous trade day")


def _published(db_path: str, source_date: str) -> bool:
    with connect(db_path) as db:
        return db.execute("SELECT 1 FROM pool_versions WHERE source_trade_date=? "
                          "AND status='published' AND member_count=100 LIMIT 1",(source_date,)).fetchone() is not None


def consecutive_failed_trade_days(db_path: str, end_day: date, limit: int=20) -> int:
    count=0; cursor=end_day
    with connect(db_path) as db:
        for _ in range(limit):
            if not _is_trade_day(cursor):
                cursor-=timedelta(days=1); continue
            text=cursor.isoformat()
            published=db.execute("SELECT 1 FROM pool_versions WHERE source_trade_date=? "
                                 "AND status='published' AND member_count=100 LIMIT 1",(text,)).fetchone()
            if published: break
            failed=db.execute("SELECT 1 FROM discovery_runs WHERE trade_date=? AND status='failed' LIMIT 1",(text,)).fetchone()
            if not failed: break
            count+=1; cursor-=timedelta(days=1)
    return count


def _notify_two_day_failure(source_day: date, failures: int, action: str) -> None:
    try:
        from core.notification_gateway import enqueue_text
        enqueue_text(
            f"截至 {source_day.isoformat()} 已连续 {failures} 个交易日失败。\n兜底动作: {action}",
            title="OpenClaw CH连续失败兜底",
            source="ch_discovery",event_type="fallback",severity="critical",
            dedup_key=f"ch_discovery:{source_day.isoformat()}:fallback:{action}",
            cooldown_seconds=86400,
        )
    except Exception:
        pass


def morning_retry_once(config: dict, today: date, run_fn=run_once) -> dict:
    source=previous_trade_day(today); source_text=source.isoformat()
    if _published(config["discovery_db"],source_text):
        result={"status":"skipped","reason":"previous trade day already published",
                "source_trade_date":source_text,"checked_at":datetime.now().isoformat(timespec="seconds")}
        atomic_json(str(HEALTH),result); return result
    try:
        payload=run_fn(config,source,1,True)
        result={"status":"published","source_trade_date":source_text,"run":payload,
                "checked_at":datetime.now().isoformat(timespec="seconds")}
        atomic_json(str(HEALTH),result); return result
    except Exception as exc:
        _notify_once_failure(source,exc)
        failures=consecutive_failed_trade_days(config["discovery_db"],source,
                                                int(config.get("max_consecutive_failures",2))+5)
        pool=production_pool_status(config["openclaw_db"])
        action="retained valid last-known-good 100-stock pool"
        restored=None
        if (failures>=int(config.get("max_consecutive_failures",2))
                and config.get("fallback_to_backup_pool",True) and not pool["valid"]):
            restored=restore_fallback_pool(config["openclaw_db"])
            action=f"restored pool_fallback_backup ({restored['count']} stocks)"
        if failures>=int(config.get("max_consecutive_failures",2)):
            _notify_two_day_failure(source,failures,action)
        result={"status":"failed","source_trade_date":source_text,"error":str(exc),
                "consecutive_failed_trade_days":failures,"production_pool":pool,
                "fallback_action":action,"restore":restored,
                "checked_at":datetime.now().isoformat(timespec="seconds")}
        atomic_json(str(HEALTH),result); return result


def main() -> int:
    parser=argparse.ArgumentParser(description="08:30 CH discovery one-shot recovery")
    parser.add_argument("--config",default=str(ROOT/"config"/"ch_discovery.json"))
    parser.add_argument("--date")
    args=parser.parse_args(); config=load_config(args.config)
    today=datetime.strptime(args.date,"%Y-%m-%d").date() if args.date else date.today()
    if not config.get("morning_retry",True):
        print(json.dumps({"status":"disabled"},ensure_ascii=False)); return 0
    result=morning_retry_once(config,today)
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))
    return 0 if result["status"] in {"skipped","published"} else 1


if __name__=="__main__": raise SystemExit(main())
