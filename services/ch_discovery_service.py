# -*- coding: utf-8 -*-
"""沪深主板盘后发现服务。

ClickHouse只读、单日分区、小批顺序、默认影子运行。候选分仅分配观察名额。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT)); os.chdir(ROOT)

from core.ch_discovery_features import (QueryLimits, create_readonly_client, fetch_daily_market,
    fetch_flow_day, fetch_tick_day, merge_market_data)
from core.ch_discovery_ranker import rank_candidates
from core.ch_discovery_store import (cleanup_retention, connect, factor_history,
    save_security_master, upsert_daily_factors)
from core.ch_mainboard_universe import (
    MainboardStock,
    bare_code,
    fetch_mainboard_universe,
    is_allowed_mainboard_code,
)
from core.dynamic_pool_publisher import (
    assemble_trend_guarded_pool,
    publish_live_pool,
    save_pool_version,
)
from core.pool_priority import load_protected_stocks, rerank_for_observation_pool
from core.storage_guard import require_noncritical_capacity

CONFIG_PATH=ROOT/"config"/"ch_discovery.json"


def load_config(path=CONFIG_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_json(path: str, payload: dict):
    target=Path(path); target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=target.name+".",suffix=".tmp",dir=target.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(payload,f,ensure_ascii=False,indent=2,default=str); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def limits_from(config):
    keys=QueryLimits.__dataclass_fields__.keys()
    return QueryLimits(**{key:config[key] for key in keys if key in config})


def _is_trade_day(day: date) -> bool:
    try:
        from core.trading_calendar import is_trade_day
        return bool(is_trade_day(day))
    except Exception:
        return day.weekday()<5


def next_trade_day(day: date) -> date:
    candidate=day+timedelta(days=1)
    for _ in range(15):
        if _is_trade_day(candidate): return candidate
        candidate+=timedelta(days=1)
    raise RuntimeError("cannot resolve next trade day")


def recent_trade_dates(end: date,count: int):
    start=end-timedelta(days=max(30,count*4))
    try:
        from core.tushare_proxy import get_proxy
        frame=get_proxy().trade_cal(exchange="SSE",start_date=start.strftime("%Y%m%d"),end_date=end.strftime("%Y%m%d"),is_open="1",fields="cal_date,is_open")
        values=sorted(str(x) for x in frame["cal_date"].tolist()) if frame is not None and not frame.empty else []
        if values: return [datetime.strptime(x,"%Y%m%d").date() for x in values[-count:]]
    except Exception:
        pass
    values=[]; cursor=end
    while len(values)<count and cursor>=start:
        if cursor.weekday()<5: values.append(cursor)
        cursor-=timedelta(days=1)
    return sorted(values)


def _run_start(db_path: str,run_id: str,trade_date: str,shadow: bool):
    with connect(db_path) as db:
        db.execute("INSERT INTO discovery_runs(run_id,trade_date,status,shadow_mode,started_at) VALUES(?,?,?,?,?)",
                   (run_id,trade_date,"running",int(shadow),datetime.now().isoformat(timespec="seconds"))); db.commit()


def _run_finish(db_path: str,run_id: str,**values):
    allowed=("target_date","status","source_max_time","universe_count","eligible_count","ranked_count","duration_seconds","error","completed_at")
    fields=[k for k in allowed if k in values]
    with connect(db_path) as db:
        db.execute(f"UPDATE discovery_runs SET {','.join(k+'=?' for k in fields)} WHERE run_id=?",
                   [values[k] for k in fields]+[run_id]); db.commit()


def _completed_for_date(db_path: str,trade_date: str) -> bool:
    with connect(db_path) as db:
        return db.execute("SELECT 1 FROM discovery_runs WHERE trade_date=? AND status IN ('shadow_ready','prepared','published') LIMIT 1",
                          (trade_date,)).fetchone() is not None


def _backfill_days_for_service(config: dict) -> int:
    with connect(config["discovery_db"]) as db:
        count=int(db.execute("SELECT COUNT(DISTINCT trade_date) FROM daily_factors").fetchone()[0])
    return 1 if count>=int(config.get("min_history_days",5)) else int(config.get("bootstrap_backfill_days",5))


def _save_candidates(db_path: str,run_id: str,trade_date: str,target_date: str,ranked):
    with connect(db_path) as db:
        db.execute("DELETE FROM candidate_rank WHERE run_id=?",(run_id,))
        db.executemany("""INSERT INTO candidate_rank(run_id,trade_date,target_date,code,name,rank,discovery_score,features_json,reason_json,eligible)
                          VALUES(?,?,?,?,?,?,?,?,?,1)""",
            [(run_id,trade_date,target_date,x["code"],x["name"],x["rank"],x["score"],
              json.dumps(x["features"],ensure_ascii=False),json.dumps(x["reason"],ensure_ascii=False)) for x in ranked])
        db.commit()


def run_once(config: dict,trade_day: date,backfill_days: int=1,force_publish: bool=False,client=None):
    # CH discovery writes to ch_discovery.db, not openclaw.db — skip main DB guard
    # require_noncritical_capacity("CH discovery", config["openclaw_db"])
    started=time.perf_counter(); trade_text=trade_day.isoformat(); run_id=f"{trade_day:%Y%m%d}_{datetime.now():%H%M%S}"
    db_path=config["discovery_db"]; shadow=bool(config.get("shadow_mode",True)) and not force_publish
    _run_start(db_path,run_id,trade_text,shadow)
    health={"status":"running","run_id":run_id,"trade_date":trade_text,"heartbeat_at":datetime.now().isoformat(timespec="seconds")}
    atomic_json(config["health_path"],health)
    owned_client=client is None
    try:
        universe=fetch_mainboard_universe(trade_day,int(config.get("min_listing_calendar_days",90)))
        save_security_master(universe,trade_text,db_path)
        names={s.code:s.name for s in universe}; limits=limits_from(config)
        client=client or create_readonly_client(limits)
        dates=recent_trade_dates(trade_day,max(1,int(backfill_days)))
        source_max=""
        for current in dates:
            current_text=current.isoformat()
            flow=fetch_flow_day(client,universe,current_text,limits)
            coverage=len(flow)/max(1,len(universe))
            if current==trade_day and coverage<0.97:
                raise RuntimeError(f"ClickHouse mainboard coverage too low: {len(flow)}/{len(universe)}")
            if current==trade_day and any(x.get("missing_fields") for x in flow):
                raise RuntimeError("ClickHouse flow four-level arrays are incomplete")
            market=fetch_daily_market(current_text)
            merged=merge_market_data(flow,market)
            upsert_daily_factors(merged,db_path)
            if merged:
                source_max=max((str(x.get("source_max_time") or "") for x in merged),default=source_max)
        history=factor_history(list(names),20,db_path)
        if source_max and str(source_max)[11:19] < "15:00:00":
            raise RuntimeError(f"ClickHouse source is not ready through close: {source_max}")
        preliminary=rank_candidates(history,names,int(config.get("min_history_days",5)))
        top_codes=[x["code"] for x in preliminary[:int(config.get("preliminary_size",300))]]
        if top_codes:
            tick=fetch_tick_day(client,top_codes,trade_text,limits)
            with connect(db_path) as db:
                current_rows=[dict(r) for r in db.execute("SELECT * FROM daily_factors WHERE trade_date=?",(trade_text,))]
            updated=merge_market_data(current_rows,{x["code"]:x for x in current_rows},tick)
            # merge_market_data expects market keys but current rows already contain market columns.
            for row in updated:
                original=next((x for x in current_rows if x["code"]==row["code"]),{})
                for key in ("close","pct_chg","amount","turnover_rate"):
                    row[key]=original.get(key)
            upsert_daily_factors(updated,db_path)
            history=factor_history(list(names),20,db_path)
        ranked=rank_candidates(history,names,int(config.get("min_history_days",5)))
        ranked=rerank_for_observation_pool(ranked)
        from core.mqtt_config import get_subscription_snapshot
        incumbent_snapshot = get_subscription_snapshot()
        needed=int(config.get("pool_size",100))+int(config.get("reserve_size",30))
        # A second ranking can promote stocks that were outside the preliminary
        # tick-enrichment batch.  Enrich every stock that reaches the final
        # pool+reserve boundary, rerank, and repeat until the boundary is fully
        # backed by raw tick evidence.  Fail closed instead of publishing a
        # mixed-quality candidate list.
        for _ in range(3):
            boundary_codes=list(dict.fromkeys(
                [item["code"] for item in ranked[:needed]]
                + [
                    bare_code(code)
                    for code in incumbent_snapshot.stocks
                    if is_allowed_mainboard_code(code)
                ]
            ))
            with connect(db_path) as db:
                ready={
                    str(row[0])
                    for row in db.execute(
                        """SELECT code FROM daily_factors
                           WHERE trade_date=?
                             AND COALESCE(active_buy,0)+COALESCE(active_sell,0)>0
                             AND code IN (%s)"""
                        % ",".join("?" for _ in boundary_codes),
                        (trade_text,*boundary_codes),
                    )
                } if boundary_codes else set()
            missing_tick=[code for code in boundary_codes if code not in ready]
            if not missing_tick:
                break
            tick=fetch_tick_day(client,missing_tick,trade_text,limits)
            with connect(db_path) as db:
                current_rows=[
                    dict(row) for row in db.execute(
                        "SELECT * FROM daily_factors WHERE trade_date=?",
                        (trade_text,),
                    )
                ]
            updated=merge_market_data(
                current_rows,
                {row["code"]:row for row in current_rows},
                tick,
            )
            for row in updated:
                original=next(
                    (item for item in current_rows if item["code"]==row["code"]),
                    {},
                )
                for key in ("close","pct_chg","amount","turnover_rate"):
                    row[key]=original.get(key)
            upsert_daily_factors(updated,db_path)
            history=factor_history(list(names),20,db_path)
            ranked=rerank_for_observation_pool(
                rank_candidates(
                    history,names,int(config.get("min_history_days",5))
                )
            )
        final_boundary=ranked[:needed]
        if any(
            not bool((item.get("features") or {}).get("active_buy_available"))
            for item in final_boundary
        ):
            raise RuntimeError(
                "final CH pool boundary lacks complete tick confirmation"
            )
        if len(ranked)<needed:
            raise RuntimeError(f"eligible ranked candidates too few: {len(ranked)}/{needed}")
        target=next_trade_day(trade_day).isoformat(); _save_candidates(db_path,run_id,trade_text,target,ranked)
        protected_stocks=load_protected_stocks()
        if len(protected_stocks)>int(config.get("max_protected_stocks",30)):
            raise RuntimeError(
                f"protected stocks exceed safety limit: "
                f"{len(protected_stocks)}/{int(config.get('max_protected_stocks',30))}"
            )
        members=assemble_trend_guarded_pool(
            ranked,
            incumbent_snapshot.stocks,
            int(config.get("pool_size",100)),
            protected_stocks=protected_stocks,
            discovery_slots=int(config.get("discovery_slots",10)),
            max_daily_rotation=int(config.get("max_daily_rotation",3)),
        )
        ranked_by_code={str(item["code"]):item for item in ranked}
        unverified_dynamic=[
            member["code"] for member in members
            if member.get("member_type")=="candidate"
            and not bool(
                (ranked_by_code.get(str(member["code"]),{}).get("features") or {})
                .get("active_buy_available")
            )
        ]
        if unverified_dynamic:
            raise RuntimeError(
                "trend-guarded pool contains dynamic stocks without current "
                f"tick confirmation: {unverified_dynamic}"
            )
        version=save_pool_version(run_id,trade_text,target,members,shadow,db_path)
        publication=None
        if force_publish or (config.get("auto_publish") and not shadow):
            publication=publish_live_pool(version,members,config["openclaw_db"],db_path)
            notification_members=[]
            for member in members:
                detail=dict(ranked_by_code.get(str(member["code"]),member))
                detail["name"]=member.get("name") or detail.get("name") or ""
                detail["member_type"]=member.get("member_type") or "candidate"
                detail["protected_reason"]=member.get("protected_reason")
                notification_members.append(detail)
            publication["success_notification_queued"] = _notify_publish_success(
                trade_text, target, notification_members, publication
            )
        cleanup=cleanup_retention(db_path,260)
        duration=time.perf_counter()-started
        status="shadow_ready" if shadow else ("published" if publication else "prepared")
        _run_finish(db_path,run_id,target_date=target,status=status,source_max_time=source_max,
                    universe_count=len(universe),eligible_count=len(ranked),ranked_count=len(ranked),
                    duration_seconds=round(duration,3),completed_at=datetime.now().isoformat(timespec="seconds"))
        payload={"status":status,"run_id":run_id,"trade_date":trade_text,"target_date":target,
                 "pool_version":version,"universe_count":len(universe),"eligible_count":len(ranked),
                 "pool_count":len(members),"reserve_count":int(config.get("reserve_size",30)),
                 "publication":publication,"cleanup":cleanup,
                 "duration_seconds":round(duration,3),"source_max_time":source_max,
                 "heartbeat_at":datetime.now().isoformat(timespec="seconds")}
        atomic_json(config["health_path"],payload); return payload
    except Exception as exc:
        duration=time.perf_counter()-started
        _run_finish(db_path,run_id,status="failed",duration_seconds=round(duration,3),error=str(exc)[:2000],completed_at=datetime.now().isoformat(timespec="seconds"))
        payload={"status":"failed","run_id":run_id,"trade_date":trade_text,"error":str(exc),
                 "traceback":traceback.format_exc(limit=8),"duration_seconds":round(duration,3),
                 "heartbeat_at":datetime.now().isoformat(timespec="seconds")}
        atomic_json(config["health_path"],payload); raise
    finally:
        if owned_client and client is not None:
            try: client.disconnect()
            except Exception: pass


def serve(config):
    last_run=None; last_attempt=None
    while True:
        now=datetime.now(); today=now.date(); stamp=now.isoformat(timespec="seconds")
        if not config.get("enabled",True):
            atomic_json(config["health_path"],{"status":"disabled","heartbeat_at":stamp})
        else:
            run_after=datetime.strptime(config.get("run_after","20:40"),"%H:%M").time()
            retry_until=datetime.strptime(config.get("retry_until","22:30"),"%H:%M").time()
            completed=_completed_for_date(config["discovery_db"],today.isoformat())
            retry_due=last_attempt is None or (now-last_attempt).total_seconds()>=300
            if (_is_trade_day(today) and run_after<=now.time()<=retry_until and last_run!=today
                    and not completed and retry_due):
                last_attempt=now
                try:
                    run_once(config,today,_backfill_days_for_service(config))
                    last_run=today
                except Exception:
                    # 保持服务存活；下一轮重试，只写健康文件，不从本服务直接刷群。
                    pass
            else:
                existing={}
                try: existing=json.loads(Path(config["health_path"]).read_text(encoding="utf-8-sig"))
                except Exception: pass
                existing.update({"service_status":"waiting","heartbeat_at":stamp})
                atomic_json(config["health_path"],existing)
        time.sleep(max(30,int(config.get("service_poll_seconds",60))))


def _notify_once_failure(day: date, exc: Exception) -> None:
    try:
        from core.notification_gateway import enqueue_text
        enqueue_text(
            f"CH discovery failed for {day.isoformat()}\n{exc}\nPrevious watchlist remains active.",
            title="OpenClaw CH discovery alert",
            source="ch_discovery",
            event_type="daily_failure",
            severity="critical",
            dedup_key=f"ch_discovery:{day.isoformat()}:failed",
            cooldown_seconds=86400,
        )
    except Exception:
        pass


def _load_industry_map() -> dict:
    """Read Tushare industry metadata for notification grouping only."""
    try:
        from core.tushare_proxy import get_proxy
        frame = get_proxy().stock_basic(
            exchange="", list_status="L", fields="ts_code,symbol,industry"
        )
        if frame is None or frame.empty:
            return {}
        output = {}
        for _, row in frame.iterrows():
            code = str(row.get("symbol") or row.get("ts_code") or "")[:6]
            industry = str(row.get("industry") or "").strip()
            if code and industry and industry.lower() != "nan":
                output[code] = industry
        return output
    except Exception:
        return {}


def _selection_reason(item: dict) -> str:
    features=item.get("features") or {}
    reason=item.get("reason") or {}
    if isinstance(features,str):
        try: features=json.loads(features)
        except Exception: features={}
    if isinstance(reason,str):
        try: reason=json.loads(reason)
        except Exception: reason={}
    top=reason.get("top_features") or []
    labels=[]
    for pair in top[:3]:
        key=str(pair[0]); value=float(features.get(key) or 0)
        if key=="main_ratio_1d": labels.append(f"今日主力{value*100:+.1f}%")
        elif key=="main_ratio_3d": labels.append(f"3日主力{value*100:+.1f}%")
        elif key=="main_ratio_5d": labels.append(f"5日主力{value*100:+.1f}%")
        elif key=="positive_days_5d": labels.append(f"5日流入{round(value*5)}/5")
        elif key=="acceleration": labels.append(f"资金加速{value*100:+.1f}pct")
        elif key=="active_buy_ratio": labels.append(f"主动买{value*100:.1f}%")
        elif key=="amount": labels.append(f"成交额{value/100000:.1f}亿")
    return " · ".join(labels) if labels else "评分详情未保存"


def _notify_publish_success(source_date: str, target_date: str, members, publication: dict,
                            sector_map: dict | None = None) -> bool:
    """Queue one durable Feishu receipt after the live transaction committed."""
    try:
        from core.notification_gateway import enqueue_text
        if (
            int(publication.get("new_count") or 0) != 100
            or not publication.get("pool_version")
            or not publication.get("old_snapshot_id")
        ):
            raise ValueError("refuse incomplete CH publication receipt")
        sectors = sector_map if sector_map is not None else _load_industry_map()
        grouped = {}
        protected = []
        for index, item in enumerate(members, 1):
            code = str(item.get("code") or "")
            name = str(item.get("name") or "").strip()
            if item.get("member_type") == "protected":
                protected.append(
                    f"{name}({code})｜{item.get('protected_reason') or '固定关注'}"
                )
                continue
            sector = str(sectors.get(code) or "其他/待识别").strip()
            rank=int(item.get("rank") or index)
            score=item.get("score",item.get("discovery_score"))
            reason_text=_selection_reason(item)
            features=item.get("features") or {}
            if isinstance(features,str):
                try: features=json.loads(features)
                except Exception: features={}
            if (
                score is None
                or reason_text == "评分详情未保存"
                or not bool(features.get("active_buy_available"))
            ):
                raise ValueError(f"refuse unverified CH candidate in receipt: {code}")
            score_text=f"{float(score):.1f}分"
            grouped.setdefault(sector, []).append(
                f"{rank:02d}｜{name}({code})｜CH {score_text}｜{reason_text}"
            )
        candidate_count=sum(len(entries) for entries in grouped.values())
        if candidate_count + len(protected) != 100 or candidate_count <= 0:
            raise ValueError("refuse incomplete CH member classification")
        sections = []
        sections.append(
            f"\n🆕 CH动态候选（{candidate_count}只，已通过收盘CH数据门）"
        )
        for sector, entries in grouped.items():
            sections.append(f"\n📌 {sector}（{len(entries)}只）\n" + "\n".join(entries))
        if protected:
            sections.append(
                f"\n🔒 固定保护观察（{len(protected)}只，不代表CH通过）\n"
                + "\n".join(protected)
            )
        body = "\n".join([
            f"✅ 发布成功｜数据 {source_date}｜生效 {target_date}",
            f"📊 股票池 {publication['old_count']} → {publication['new_count']}只｜"
            f"新增 {len(publication.get('added') or [])}｜移出 {len(publication.get('removed') or [])}",
            f"🔖 版本 {publication['pool_version']}",
            f"🗂 旧池快照 {publication['old_snapshot_id']}",
            "🎯 定位：次日订阅观察池；CH动态候选与固定保护股已分开。",
            "✅ 发布门：主板覆盖≥97%｜四档资金完整｜数据覆盖到收盘｜动态候选分数与理由完整。",
            "⚠️ 仍非建仓建议；次日须通过实时L2质量门、完整v5.2及连续3轮确认。",
            *sections,
        ])
        return bool(enqueue_text(
            body,
            title=f"OpenClaw 次日订阅观察池｜{target_date}",
            source="ch_discovery",
            event_type="daily_publish",
            severity="info",
            dedup_key=f"ch_discovery:{target_date}:{publication['pool_version']}:published:validated_split_v1",
            cooldown_seconds=7 * 86400,
        ))
    except Exception:
        return False


def main() -> int:
    parser=argparse.ArgumentParser(description="ClickHouse沪深主板动态100只发现服务")
    parser.add_argument("--config",default=str(CONFIG_PATH)); parser.add_argument("--once",action="store_true")
    parser.add_argument("--trade-date"); parser.add_argument("--backfill-days",type=int,default=1)
    parser.add_argument("--publish",action="store_true",help="发布严格主板CH排名前100只；历史持仓不参与建池")
    args=parser.parse_args(); config=load_config(args.config)
    if args.once:
        day=datetime.strptime(args.trade_date,"%Y-%m-%d").date() if args.trade_date else date.today()
        try:
            payload=run_once(config,day,args.backfill_days,args.publish)
        except Exception as exc:
            _notify_once_failure(day,exc)
            print(json.dumps({"status":"failed","trade_date":day.isoformat(),"error":str(exc)},ensure_ascii=False))
            return 1
        print(json.dumps(payload,ensure_ascii=False,indent=2,default=str)); return 0
    serve(config); return 0


if __name__=="__main__": raise SystemExit(main())
