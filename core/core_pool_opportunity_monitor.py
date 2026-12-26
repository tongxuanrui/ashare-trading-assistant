# -*- coding: utf-8 -*-
"""Core-pool entry-opportunity monitor.

This process is deliberately separate from ``position_monitor``:
* holdings monitor = risk / exit protection;
* this monitor = entry observation for enabled ``pool_locked_codes`` that are
  not already held.

It consumes v5.2 results but never imports or modifies the locked scoring
engine. A signal requires the completed daily AB publication plus independent
quote consistency. Intraday L2 is attached as risk context; historical replay
showed that using positive-flow rounds as a mandatory admission gate delayed
entries and materially reduced returns.
"""
from __future__ import annotations

import json
import os
import ctypes
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
import time
from typing import Mapping, Sequence


from core.channel_b_scanner import (
    EXPANDED_POSITION_RANK_PENALTY,
    position_tier,
    recent_trade_dates,
    scan as scan_daily_ab,
)
from core.ab_candidate_store import load_candidates as load_ab_candidates, load_run as load_ab_run
from core.l2_pg import fetchall_dict
from core.notification_gateway import enqueue_text
from core.tushare_proxy import get_proxy
from core.adaptive_exit import profile_from_daily_rows
from core.zb_early_observation import load_observation_policy, scan_early_observations


INTERVAL_SECONDS = 300
EXCHANGE_TZ = timezone(timedelta(hours=8))
MIN_V52_SCORE = 60.0
MAX_DAILY_RISE = 5.0
MAX_PREVIOUS_CLOSE_DEVIATION = 0.02
MAX_L2_AGE_SECONDS = 90.0
MIN_TRANS_COUNT = 50
MIN_BUY_AMOUNT_RATIO = 0.52
BIG_ORDER_AMOUNT = 300_000
# The signal payload has no material-upgrade state.  Repeating the same
# confirmed candidate every 30 minutes adds noise without adding evidence.
# A code may therefore notify only once per trading day; a future upgrade
# event must use a distinct event type/dedup key.
ALERT_COOLDOWN_SECONDS = 24 * 60 * 60
INTRADAY_CONFIRMATION_ROUNDS = 2
# Audited account replay parameters.  These govern notification sizing only;
# they never alter the daily AB admission gates or submit broker orders.
BASE_POSITION_PCT = 15.0
MAX_PORTFOLIO_POSITIONS = 5
TYPICAL_HOLD_SESSIONS = (3, 5)
ROOT = Path(__file__).resolve().parents[1]
HEALTH_PATH = ROOT / "logs" / "core_pool_opportunity_health.json"
_TRADE_DATE_CACHE: dict[str,list[str]] = {}
_INTRADAY_CONFIRMATION_DATE: date | None = None
_INTRADAY_CONFIRMATION_COUNTS: dict[str,int] = {}
_INTRADAY_NOTIFIED_DATE: date | None = None
_INTRADAY_NOTIFIED_CODES: set[str] = set()
_EARLY_CACHE_KEY: tuple | None = None
_EARLY_CACHE_ROWS: list[dict] = []
_EARLY_CONFIRMATION_DATE: date | None = None
_EARLY_CONFIRMATION_COUNTS: dict[str,int] = {}
_EARLY_NOTIFIED_DATE: date | None = None
_EARLY_NOTIFIED_CODES: set[str] = set()


class AlreadyRunning(RuntimeError):
    pass


class SingleInstance:
    """Keep scheduled and manual launchers from duplicating group alerts."""

    def __init__(self, name: str = "OpenClawCorePoolOpportunityPrimary"):
        self.name = name
        self.handle = None

    def acquire(self) -> None:
        if os.name != "nt":
            return
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        self.handle = kernel32.CreateMutexW(None, False, f"Global\\{self.name}")
        if not self.handle:
            raise OSError("CreateMutexW failed")
        if kernel32.GetLastError() == 183:
            kernel32.CloseHandle(self.handle)
            self.handle = None
            raise AlreadyRunning("another core-pool opportunity monitor is running")

    def release(self) -> None:
        if self.handle and os.name == "nt":
            ctypes.windll.kernel32.ReleaseMutex(self.handle)
            ctypes.windll.kernel32.CloseHandle(self.handle)
            self.handle = None


def bare_code(value: object) -> str:
    return str(value or "").split(".")[0][:6]


def completed_trade_dates(pro, now: datetime, count: int = 5) -> list[str]:
    """Latest completed sessions, excluding the currently trading day."""
    key=f"{now.date().isoformat()}:{int(count)}"
    cached=_TRADE_DATE_CACHE.get(key)
    if cached:
        return cached
    values=recent_trade_dates(
        pro,as_of=now.date()-timedelta(days=1),count=count
    )
    normalized=[
        datetime.strptime(value.replace("-",""),"%Y%m%d").date().isoformat()
        for value in values
    ]
    _TRADE_DATE_CACHE.clear()
    _TRADE_DATE_CACHE[key]=normalized
    return normalized


def tolerant_score_trend(
    history: Sequence[Mapping],
    required_dates: Sequence[str],
    *,
    max_pullback_points: float = 8.0,
) -> dict:
    """Five-session rising trend that permits one repaired pullback."""
    ordered=[
        {
            "trade_date":str(item.get("trade_date") or "")[:10],
            "score":float(item["score"]),
        }
        for item in history
        if item.get("trade_date") and item.get("score") is not None
    ]
    dates=[item["trade_date"] for item in ordered]
    scores=[item["score"] for item in ordered]
    expected=[str(value)[:10] for value in required_dates]
    if len(scores)!=len(expected) or dates!=expected:
        return {
            "rising":False,"scores":scores,"dates":dates,"gain":0.0,
            "reason":"评分未覆盖最近连续完成交易日",
        }
    deltas=[right-left for left,right in zip(scores,scores[1:])]
    pullbacks=[(index,delta) for index,delta in enumerate(deltas) if delta<0]
    x_mean=(len(scores)-1)/2
    y_mean=sum(scores)/len(scores)
    denominator=sum((index-x_mean)**2 for index in range(len(scores)))
    slope=(
        sum((index-x_mean)*(value-y_mean) for index,value in enumerate(scores))
        / denominator
        if denominator else 0.0
    )
    repaired=(
        not pullbacks
        or (
            pullbacks[0][0] < len(deltas)-1
            and scores[-1] >= max(scores[:pullbacks[0][0]+1])
        )
    )
    rising=all((
        scores[-1]>scores[0],
        slope>0,
        len(pullbacks)<=1,
        not pullbacks or abs(pullbacks[0][1])<=max_pullback_points,
        repaired,
    ))
    return {
        "rising":rising,"scores":scores,"dates":dates,
        "gain":round(scores[-1]-scores[0],2),
        "slope":round(slope,4),
        "pullback_days":len(pullbacks),
        "reason":(
            "五日整体上升，允许一次有限且已修复回撤"
            if rising else "五日趋势未满足"
        ),
    }


def strict_three_day_score_trend(
    history: Sequence[Mapping],
    required_dates: Sequence[str],
) -> dict:
    """Hard entry gate: latest three completed score sessions never decline."""
    ordered=[
        {
            "trade_date":str(item.get("trade_date") or "")[:10],
            "score":float(item["score"]),
        }
        for item in history
        if item.get("trade_date") and item.get("score") is not None
    ]
    expected=[str(value)[:10] for value in required_dates][-3:]
    latest=ordered[-3:]
    dates=[item["trade_date"] for item in latest]
    scores=[item["score"] for item in latest]
    if len(scores)!=3 or dates!=expected:
        return {
            "rising":False,"scores":scores,"dates":dates,"gain":0.0,
            "reason":"latest_three_score_dates_incomplete",
        }
    rising=(
        scores[-1]>=scores[-2]>=scores[-3]
        and scores[-1]>scores[-3]
    )
    return {
        "rising":rising,
        "scores":scores,
        "dates":dates,
        "gain":round(scores[-1]-scores[-3],2),
        "reason":(
            "latest_three_non_decreasing"
            if rising else "latest_three_not_stably_rising"
        ),
    }


def load_targets() -> list[dict]:
    return fetchall_dict(
        """
        SELECT l.code,l.name,l.priority,l.reason
        FROM pool_locked_codes l
        LEFT JOIN current_holdings h
          ON split_part(h.code,'.',1)=l.code AND h.shares>0
        WHERE l.enabled AND h.code IS NULL
        ORDER BY l.priority,l.code
        """
    )


def load_active_holding_count() -> int:
    """Count distinct live positions for the account-level slot limit."""
    rows = fetchall_dict(
        """
        SELECT COUNT(DISTINCT split_part(code,'.',1)) AS holding_count
        FROM current_holdings
        WHERE shares>0
        """
    )
    return int((rows[0] if rows else {}).get("holding_count") or 0)


def build_position_plan(*, holding_count: int, candidate_rank: int) -> dict:
    """Map a ranked AB candidate to the replayed 15%-per-slot portfolio plan."""
    held = max(0, int(holding_count))
    rank = max(1, int(candidate_rank))
    available_slots = max(0, MAX_PORTFOLIO_POSITIONS-held)
    actionable = rank <= available_slots
    return {
        "holding_count": held,
        "available_slots": available_slots,
        "actionable": actionable,
        "position_pct": BASE_POSITION_PCT if actionable else 0.0,
        "priority_label": "首选" if rank == 1 else f"第{rank}顺位",
    }


def load_mqtt_pool_targets() -> list[dict]:
    """Return the exact authoritative MQTT top 100 in subscription order."""
    rows = fetchall_dict(
        """
        SELECT p.position,p.code,
               COALESCE(NULLIF(l.name,''),NULLIF(w.name,''),p.code) AS name,
               EXISTS (
                 SELECT 1 FROM current_holdings h
                 WHERE split_part(h.code,'.',1)=p.code AND h.shares>0
               ) AS held
        FROM mqtt_subscription_pool p
        LEFT JOIN pool_locked_codes l ON l.code=p.code AND l.enabled
        LEFT JOIN watchlist w ON split_part(w.code,'.',1)=p.code AND w.is_active
        ORDER BY p.position
        """
    )
    if len(rows) != 100:
        raise RuntimeError(f"authoritative MQTT pool is not exactly 100: {len(rows)}")
    positions = [int(row["position"]) for row in rows]
    if positions != list(range(1, 101)):
        raise RuntimeError("authoritative MQTT pool positions are not contiguous 1..100")
    return rows


def load_authoritative_targets(signal_date: str) -> tuple[list[dict], dict]:
    """Return only yesterday's completed AB list, excluding current holdings.

    A missing run is generated once from completed historical data.  A
    completed zero-candidate run is authoritative and is never confused with
    a failed/missing publication.
    """
    run = load_ab_run(signal_date)
    if run is None:
        scan_daily_ab(
            as_of=datetime.strptime(signal_date, "%Y-%m-%d").date(),
            locked_pool=True, persist=True, top=0,
        )
        run = load_ab_run(signal_date)
    if run is None:
        raise RuntimeError(f"AB publication missing after scan: {signal_date}")
    eligible = {row["code"]: row for row in load_targets()}
    output = []
    for row in load_ab_candidates(signal_date):
        target = eligible.get(row["code"])
        if target:
            output.append({**target, "ab_score": row["score"],
                           "ab_ranking_score": row["ranking_score"]})
    return output, run


def load_v52_history(codes: Sequence[str], limit_days: int = 5) -> dict[str,list[dict]]:
    if not codes:
        return {}
    rows = fetchall_dict(
        """
        WITH complete AS (
          SELECT split_part(stock_code,'.',1) code,v5_score,v5_raw_json,ts,id,
                 (v5_raw_json->>'l2_date')::date score_date
          FROM analysis_trail
          WHERE v5_score>0
            AND v5_raw_json ? 'pma20'
            AND COALESCE(v5_raw_json->>'l2_date','')
                ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND split_part(stock_code,'.',1)=ANY(%s)
        ),
        daily AS (
          SELECT *,ROW_NUMBER() OVER (
            PARTITION BY code,score_date ORDER BY ts DESC,id DESC
          ) same_day_rank
          FROM complete
        ),
        numbered AS (
          SELECT *,ROW_NUMBER() OVER (
            PARTITION BY code ORDER BY score_date DESC
          ) day_rank
          FROM daily WHERE same_day_rank=1
        )
        SELECT code,v5_score,score_date,
               (v5_raw_json->>'pma20')::double precision pma20,
               (v5_raw_json->>'close')::double precision close
        FROM numbered WHERE day_rank<=%s
        ORDER BY code,score_date
        """,
        (list(codes),int(limit_days)),
    )
    output: dict[str,list[dict]] = defaultdict(list)
    for row in rows:
        output[row["code"]].append({
            "score":float(row["v5_score"]),
            "trade_date":row["score_date"].isoformat(),
            "pma20":float(row["pma20"]),
            "close":float(row["close"]),
        })
    return dict(output)


def _exchange_time(value: datetime) -> datetime:
    """Feed clocks are local to the exchange, including naive caller timestamps."""
    if value.tzinfo is None:
        return value.replace(tzinfo=EXCHANGE_TZ)
    return value.astimezone(EXCHANGE_TZ)


def load_l2_evidence(codes: Sequence[str], now: datetime) -> dict[str,dict]:
    """Aggregate only trades that both occurred and were recorded by the scan."""
    if not codes:
        return {}
    now = _exchange_time(now)
    start5=now-timedelta(minutes=5)
    start10=now-timedelta(minutes=10)
    def event_key(value: datetime) -> int:
        return int(value.strftime("%H%M%S") + f"{value.microsecond//1000:03d}")
    key5=event_key(start5)
    key10=event_key(start10)
    rows=fetchall_dict(
        """
        SELECT code,
          COUNT(*) FILTER (WHERE bs_flag IN ('B','S')) trans_count,
          MAX(created_at) FILTER (WHERE bs_flag IN ('B','S')) latest_at,
          COUNT(*) FILTER (
            WHERE bs_flag IN ('B','S') AND buy_no>0 AND sell_no>0
          ) direction_valid_count,
          COUNT(*) FILTER (
            WHERE buy_no>0 AND sell_no>0 AND (
              (bs_flag='B' AND buy_no<=sell_no)
              OR (bs_flag='S' AND buy_no>=sell_no)
            )
          ) direction_mismatch_count,
          COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='B'),0) buy_amount,
          COALESCE(SUM(trade_amount) FILTER (WHERE bs_flag='S'),0) sell_amount,
          COALESCE(SUM(trade_amount) FILTER (
            WHERE bs_flag='B' AND trade_amount>=%s),0) big_buy,
          COALESCE(SUM(trade_amount) FILTER (
            WHERE bs_flag='S' AND trade_amount>=%s),0) big_sell,
          COALESCE(SUM(CASE WHEN trade_time::bigint>=%s AND bs_flag='B'
                            THEN trade_amount
                            WHEN trade_time::bigint>=%s AND bs_flag='S'
                            THEN -trade_amount ELSE 0 END),0) net_5m,
          COALESCE(SUM(CASE WHEN trade_time::bigint>=%s AND trade_time::bigint<%s
                                 AND bs_flag='B' THEN trade_amount
                            WHEN trade_time::bigint>=%s AND trade_time::bigint<%s
                                 AND bs_flag='S' THEN -trade_amount
                            ELSE 0 END),0) net_prev_5m
        FROM l2_trans
        WHERE trade_date=%s AND code=ANY(%s)
          AND bs_flag IN ('B','S')
          AND trade_time::bigint<=%s AND created_at<=%s
        GROUP BY code
        """,
        (
            BIG_ORDER_AMOUNT,BIG_ORDER_AMOUNT,
            key5,key5,
            key10,key5,key10,key5,
            now.date(),list(codes),event_key(now),now,
        ),
    )
    return {row["code"]:row for row in rows}


def load_quotes(codes: Sequence[str], pro=None) -> dict[str,dict]:
    if not codes:
        return {}
    pro=pro or get_proxy()
    ts_codes=[
        code+(".SH" if code.startswith("6") else ".SZ")
        for code in codes
    ]
    frame=pro.rt_k(ts_code=",".join(ts_codes))
    if frame is None or frame.empty:
        return {}
    result={}
    for row in frame.to_dict("records"):
        code=bare_code(row.get("ts_code"))
        try:
            close=float(row.get("close") or 0)
            pre_close=float(row.get("pre_close") or 0)
        except (TypeError,ValueError):
            continue
        if code and close>0 and pre_close>0:
            result[code]={
                "close":close,
                "pre_close":pre_close,
                "pct":(close/pre_close-1)*100,
            }
    return result


def evaluate_candidate(
    *,
    code: str,
    name: str,
    history: Sequence[Mapping],
    quote: Mapping | None,
    l2: Mapping | None,
    now: datetime,
    required_score_dates: Sequence[str],
) -> tuple[dict | None,list[str]]:
    failures=[]
    # The latest three completed score sessions are the only hard trend gate.
    # Five-session behavior is retained as context and never vetoes a fresh
    # three-session turn merely because of an older pullback.
    trend=strict_three_day_score_trend(history,required_score_dates)
    five_day_context=tolerant_score_trend(history,required_score_dates)
    if not trend["rising"]:
        failures.append("v52_trend")
    latest=history[-1] if history else {}
    score=float(latest.get("score") or 0)
    pma20=float(latest.get("pma20") or 999)
    previous_close=float(latest.get("close") or 0)
    if score<MIN_V52_SCORE: failures.append("v52_score")
    tier=position_tier({"pma20":pma20,"pct_chg":float(latest.get("pct_chg") or 0)})
    if tier is None: failures.append("low_position")
    if not quote:
        failures.append("quote")
        pct=999.0
        quote_deviation=999.0
    else:
        pct=float(quote["pct"])
        quote_deviation=(
            abs(previous_close-float(quote["pre_close"]))/float(quote["pre_close"])
            if previous_close>0 else 999.0
        )
        if quote_deviation>MAX_PREVIOUS_CLOSE_DEVIATION:
            failures.append("price_consistency")
        if pct>MAX_DAILY_RISE:
            failures.append("chasing")
    if not l2:
        intraday = {
            "buy_ratio":0.0,"big_buy":0.0,"big_sell":0.0,
            "net_5m":0.0,"net_prev_5m":0.0,
        }
        intraday_warnings = ["l2_missing"]
    else:
        latest_at=l2.get("latest_at")
        age=(_exchange_time(now)-_exchange_time(latest_at)).total_seconds() if latest_at else 999999
        intraday, intraday_warnings = evaluate_intraday_gate(
            l2=l2, pct=pct, age_seconds=age,
        )
    buy_ratio=float(intraday["buy_ratio"])
    if failures:
        return None,failures
    ranking=score+float(trend["gain"])+buy_ratio*20
    if tier=="expanded": ranking-=EXPANDED_POSITION_RANK_PENALTY
    return {
        "code":code,"name":name,"score":score,"score_gain":trend["gain"],
        "scores":trend["scores"],"pma20":pma20,"position_tier":tier,
        "close":float(quote["close"]),"pct":pct,
        "buy_ratio":buy_ratio,
        "big_net":intraday["big_buy"]-intraday["big_sell"],
        "net_5m":intraday["net_5m"],
        "intraday_warnings":intraday_warnings,
        "five_day_context":{
            "rising":bool(five_day_context.get("rising")),
            "gain":float(five_day_context.get("gain") or 0),
            "slope":five_day_context.get("slope"),
        },
        "ranking_score":ranking,
    },[]


def evaluate_intraday_gate(*, l2: Mapping, pct: float,
                           age_seconds: float) -> tuple[dict, list[str]]:
    """Shared production/replay five-minute gate; daily AB is evaluated first."""
    failures=[]
    buy=float(l2.get("buy_amount") or 0)
    sell=float(l2.get("sell_amount") or 0)
    buy_ratio=buy/max(buy+sell,1.0)
    big_buy=float(l2.get("big_buy") or 0)
    big_sell=float(l2.get("big_sell") or 0)
    net5=float(l2.get("net_5m") or 0)
    previous5=float(l2.get("net_prev_5m") or 0)
    if pct>MAX_DAILY_RISE: failures.append("chasing")
    if not 0 <= age_seconds <= MAX_L2_AGE_SECONDS: failures.append("l2_stale")
    if int(l2.get("trans_count") or 0)<MIN_TRANS_COUNT: failures.append("l2_thin")
    if int(l2.get("direction_valid_count") or 0)<=0:
        failures.append("direction_evidence_missing")
    if int(l2.get("direction_mismatch_count") or 0)>0:
        failures.append("bs_order_direction_mismatch")
    if buy_ratio<MIN_BUY_AMOUNT_RATIO: failures.append("full_day_buy_ratio")
    if big_buy<=big_sell: failures.append("full_day_big_order")
    if net5<=0 or net5+previous5<=0:
        failures.append("five_minute_confirmation")
    return {
        "buy_ratio":buy_ratio,"big_buy":big_buy,"big_sell":big_sell,
        "net_5m":net5,"net_prev_5m":previous5,
    }, failures


def evaluate_intraday_pool_candidate(
    *,
    code: str,
    name: str,
    history: Sequence[Mapping],
    quote: Mapping | None,
    l2: Mapping | None,
    now: datetime,
    required_score_dates: Sequence[str],
) -> tuple[dict | None,list[str]]:
    """Strict live discovery lane; it does not redefine the daily AB signal."""
    candidate, failures = evaluate_candidate(
        code=code,
        name=name,
        history=history,
        quote=quote,
        l2=l2,
        now=now,
        required_score_dates=required_score_dates,
    )
    if candidate is None:
        return None, failures
    warnings = list(candidate.get("intraday_warnings") or [])
    if warnings:
        return None, warnings
    return candidate, []


def advance_intraday_confirmations(
    qualifying_codes: Sequence[str], trading_date: date,
) -> dict[str,int]:
    """Require consecutive rounds and reset immediately when evidence breaks."""
    global _INTRADAY_CONFIRMATION_DATE, _INTRADAY_CONFIRMATION_COUNTS
    if _INTRADAY_CONFIRMATION_DATE != trading_date:
        _INTRADAY_CONFIRMATION_DATE = trading_date
        _INTRADAY_CONFIRMATION_COUNTS = {}
    active = {bare_code(code) for code in qualifying_codes}
    _INTRADAY_CONFIRMATION_COUNTS = {
        code: count for code, count in _INTRADAY_CONFIRMATION_COUNTS.items()
        if code in active
    }
    for code in active:
        _INTRADAY_CONFIRMATION_COUNTS[code] = (
            _INTRADAY_CONFIRMATION_COUNTS.get(code, 0) + 1
        )
    return dict(_INTRADAY_CONFIRMATION_COUNTS)


def advance_early_observation_confirmations(
    qualifying_codes: Sequence[str], trading_date: date,
) -> dict[str,int]:
    """Track the early lane independently from the existing live lane."""
    global _EARLY_CONFIRMATION_DATE, _EARLY_CONFIRMATION_COUNTS
    if _EARLY_CONFIRMATION_DATE != trading_date:
        _EARLY_CONFIRMATION_DATE = trading_date
        _EARLY_CONFIRMATION_COUNTS = {}
    active = {bare_code(code) for code in qualifying_codes}
    _EARLY_CONFIRMATION_COUNTS = {
        code: count for code, count in _EARLY_CONFIRMATION_COUNTS.items()
        if code in active
    }
    for code in active:
        _EARLY_CONFIRMATION_COUNTS[code] = _EARLY_CONFIRMATION_COUNTS.get(code, 0) + 1
    return dict(_EARLY_CONFIRMATION_COUNTS)


def load_daily_early_observations(*, targets: Sequence[Mapping], signal_date: str,
                                  pro) -> list[dict]:
    """Compute the completed daily observation layer once per pool version/day."""
    global _EARLY_CACHE_KEY, _EARLY_CACHE_ROWS
    pairs = tuple((row["code"], row.get("name") or row["code"]) for row in targets)
    key = (signal_date, pairs)
    if _EARLY_CACHE_KEY != key:
        _EARLY_CACHE_ROWS = scan_early_observations(
            as_of=datetime.strptime(signal_date, "%Y-%m-%d").date(),
            pool_pairs=pairs,
            pro=pro,
        )
        _EARLY_CACHE_KEY = key
    return list(_EARLY_CACHE_ROWS)


def evaluate_early_intraday_observation(*, daily: Mapping, quote: Mapping | None,
                                        l2: Mapping | None, now: datetime
                                        ) -> tuple[dict | None,list[str]]:
    """Attach clean repeated L2 context without promoting observation to AB."""
    failures=[]
    if not quote:
        return None,["quote"]
    signal_close=float(daily.get("signal_close") or 0)
    pre_close=float(quote.get("pre_close") or 0)
    if signal_close<=0 or pre_close<=0 or abs(signal_close-pre_close)/pre_close>MAX_PREVIOUS_CLOSE_DEVIATION:
        failures.append("price_consistency")
    pct=float(quote.get("pct") or 0)
    if pct>MAX_DAILY_RISE:
        failures.append("chasing")
    if not l2:
        failures.append("l2_missing")
        return None,failures
    latest_at=l2.get("latest_at")
    age=(_exchange_time(now)-_exchange_time(latest_at)).total_seconds() if latest_at else 999999
    intraday,warnings=evaluate_intraday_gate(l2=l2,pct=pct,age_seconds=age)
    failures.extend(warnings)
    if failures:
        return None,list(dict.fromkeys(failures))
    return {
        **dict(daily),
        "close":float(quote["close"]),
        "pct":pct,
        "buy_ratio":float(intraday["buy_ratio"]),
        "big_net":float(intraday["big_buy"])-float(intraday["big_sell"]),
        "net_5m":float(intraday["net_5m"]),
        "net_prev_5m":float(intraday["net_prev_5m"]),
    },[]


def build_entry_reference(pro, code: str, current_price: float, today: date) -> dict:
    """Use the proven adaptive-exit volatility bands for complete price references."""
    ts_code = bare_code(code) + (".SH" if bare_code(code).startswith("6") else ".SZ")
    frame = pro.daily(
        ts_code=ts_code,
        start_date=(today-timedelta(days=120)).strftime("%Y%m%d"),
        end_date=(today-timedelta(days=1)).strftime("%Y%m%d"),
        fields="ts_code,trade_date,high,low,close,pre_close",
    )
    rows = [] if frame is None or frame.empty else list(frame.to_dict("records"))
    profile, profile_as_of = profile_from_daily_rows(rows, today)
    if int(profile.get("sample_count") or 0) < 20:
        raise RuntimeError(f"{code} has fewer than 20 completed bars for entry risk plan")
    price = float(current_price)
    return {
        "entry_low": price * 0.995,
        "entry_high": price * 1.002,
        "hard_stop": price * (1-float(profile["hard_stop_pct"])),
        "first_target": price * (1+float(profile["arm_pct"])),
        "hard_stop_pct": float(profile["hard_stop_pct"]),
        "arm_pct": float(profile["arm_pct"]),
        "trail_pct": float(profile["trail_pct"]),
        "max_hold_sessions": int(profile["max_hold_sessions"]),
        "sample_count": int(profile["sample_count"]),
        "band": profile["band"],
        "profile_as_of": profile_as_of.isoformat() if profile_as_of else None,
    }


def scan_mqtt_pool_once(
    *, now: datetime | None=None, pro=None, notify: bool=True,
) -> list[dict]:
    """Scan all 100 subscribed stocks and publish only repeated strict evidence."""
    global _INTRADAY_NOTIFIED_DATE, _INTRADAY_NOTIFIED_CODES
    global _EARLY_NOTIFIED_DATE, _EARLY_NOTIFIED_CODES
    now = _exchange_time(now) if now is not None else datetime.now(EXCHANGE_TZ)
    pro = pro or get_proxy()
    targets = load_mqtt_pool_targets()
    codes = [row["code"] for row in targets]
    names = {row["code"]: row["name"] for row in targets}
    held = {row["code"]: bool(row["held"]) for row in targets}
    expected_score_dates = completed_trade_dates(pro, now, count=5)
    signal_date = expected_score_dates[-1]
    histories = load_v52_history(codes)
    quotes = load_quotes(codes, pro=pro)
    l2 = load_l2_evidence(codes, now)
    early_error = None
    early_policy = load_observation_policy()
    early_mode = early_policy["mode"]
    if early_mode == "off":
        early_daily = []
    else:
        try:
            early_daily = load_daily_early_observations(
                targets=targets, signal_date=signal_date, pro=pro,
            )
        except Exception as exc:
            early_daily = []
            early_error = str(exc)
            print(f"提前观察层不可用: {exc}", file=sys.stderr)
    qualifying = []
    rejected = defaultdict(int)
    for code in codes:
        candidate, failures = evaluate_intraday_pool_candidate(
            code=code,
            name=names.get(code) or code,
            history=histories.get(code, []),
            quote=quotes.get(code),
            l2=l2.get(code),
            now=now,
            required_score_dates=expected_score_dates,
        )
        if candidate:
            candidate["held"] = held.get(code, False)
            qualifying.append(candidate)
        else:
            for failure in failures:
                rejected[failure] += 1
    qualifying.sort(key=lambda item:(-item["ranking_score"],item["code"]))
    counts = advance_intraday_confirmations(
        [item["code"] for item in qualifying], now.date()
    )
    confirmed = [
        item for item in qualifying
        if counts.get(item["code"], 0) >= INTRADAY_CONFIRMATION_ROUNDS
    ]
    early_qualifying=[]
    early_rejected=defaultdict(int)
    for daily in early_daily:
        item,failures=evaluate_early_intraday_observation(
            daily=daily,quote=quotes.get(daily["code"]),l2=l2.get(daily["code"]),now=now,
        )
        if item:
            item["held"]=held.get(item["code"],False)
            early_qualifying.append(item)
        else:
            for failure in failures:
                early_rejected[failure]+=1
    early_qualifying.sort(key=lambda item:(-item["ranking_score"],item["code"]))
    early_counts=advance_early_observation_confirmations(
        [item["code"] for item in early_qualifying],now.date()
    )
    early_confirmed=[
        item for item in early_qualifying
        if early_counts.get(item["code"],0)>=INTRADAY_CONFIRMATION_ROUNDS
    ]
    if _INTRADAY_NOTIFIED_DATE != now.date():
        _INTRADAY_NOTIFIED_DATE = now.date()
        _INTRADAY_NOTIFIED_CODES = set()
    if _EARLY_NOTIFIED_DATE != now.date():
        _EARLY_NOTIFIED_DATE = now.date()
        _EARLY_NOTIFIED_CODES = set()
    if notify:
        for item in confirmed:
            if item["code"] in _INTRADAY_NOTIFIED_CODES:
                continue
            try:
                plan = build_entry_reference(
                    pro, item["code"], item["close"], now.date()
                )
            except Exception as exc:
                rejected["risk_plan"] += 1
                print(f"{item['code']} risk plan unavailable: {exc}", file=sys.stderr)
                continue
            scores = "→".join(f"{value:g}" for value in item["scores"])
            action = "持仓加仓观察" if item["held"] else "新建仓观察"
            text = (
                f"股票：{item['name']}({item['code']})\n"
                f"类型：前100盘中L2·{action}（连续{counts[item['code']]}轮）\n"
                f"趋势：v5.2 {scores}，当前{item['score']:.0f}分；"
                f"MA20 {item['pma20']:+.1f}%\n"
                f"盘中：涨幅{item['pct']:+.1f}%，买方金额{item['buy_ratio']:.1%}，"
                f"30万以上大单净额{item['big_net']/10000:+.0f}万，"
                f"最近5分钟净额{item['net_5m']/10000:+.0f}万\n"
                f"参考买入区间：{plan['entry_low']:.2f}～{plan['entry_high']:.2f}\n"
                f"自适应硬止损参考：{plan['hard_stop']:.2f}\n"
                f"首个止盈激活参考：{plan['first_target']:.2f}\n"
                "结论：仅进入建仓观察；严禁高于区间追涨，实际成交后重新冻结自适应参数。"
            )
            enqueue_text(
                text,
                source="core_pool_opportunity_monitor",
                title="🟢 前100盘中L2·建仓观察",
                event_type="intraday_pool_entry_observation",
                severity="info",
                dedup_key=f"pool-entry:{now.date()}:{item['code']}",
                cooldown_seconds=ALERT_COOLDOWN_SECONDS,
                max_age_seconds=10*60,
                metadata={
                    "code":item["code"],"score":item["score"],
                    "confirmation_rounds":counts[item["code"]],
                },
            )
            _INTRADAY_NOTIFIED_CODES.add(item["code"])
        for item in early_confirmed if early_mode == "enforce" else []:
            if item["code"] in _EARLY_NOTIFIED_CODES:
                continue
            if not item.get("tradeable_mainboard", True):
                continue
            scores="→".join(f"{value:g}" for value in item["score_series"])
            gates=" ".join(
                f"{name}{'✅' if item[name] else '❌'}" for name in ("A","low","B","CH")
            )
            text=(
                f"股票：{item['name']}({item['code']})\n"
                f"类型：珍宝岛提前观察（{item['path']}，连续{early_counts[item['code']]}轮）\n"
                f"四门：{gates}；缺失：{'/'.join(item['missing_gates']) or '无'}\n"
                f"趋势：v5.2 {scores}，当前{item['score']:.0f}分；"
                f"MA20 {item['pma20']:+.1f}%\n"
                f"盘中参考：涨幅{item['pct']:+.1f}%，买方金额{item['buy_ratio']:.1%}，"
                f"30万以上大单净额{item['big_net']/10000:+.0f}万，"
                f"最近5分钟净额{item['net_5m']/10000:+.0f}万\n"
                "结论：仅提前观察，不是正式AB，不构成建仓信号；等待缺失门补齐。"
            )
            enqueue_text(
                text,source="core_pool_opportunity_monitor",
                title="🟡 珍宝岛提前观察·非建仓信号",
                event_type="zb_early_observation",
                severity="info",
                dedup_key=f"zb-early:{now.date()}:{item['code']}",
                cooldown_seconds=ALERT_COOLDOWN_SECONDS,
                max_age_seconds=10*60,
                metadata={
                    "code":item["code"],"score":item["score"],
                    "path":item["path"],"formal_ab":False,
                    "confirmation_rounds":early_counts[item["code"]],
                },
            )
            _EARLY_NOTIFIED_CODES.add(item["code"])
    health = {
        "updated_at":now.isoformat(timespec="seconds"),
        "mode":"mqtt_top100_intraday_entry",
        "target_count":len(codes),
        "round_candidate_count":len(qualifying),
        "round_candidate_codes":[item["code"] for item in qualifying],
        "confirmed_count":len(confirmed),
        "confirmed_codes":[item["code"] for item in confirmed],
        "confirmation_counts":counts,
        "confirmation_rounds_required":INTRADAY_CONFIRMATION_ROUNDS,
        "early_observation_signal_date":signal_date,
        "early_observation_mode":early_mode,
        "early_observation_policy_reason":early_policy.get("reason"),
        "early_observation_daily_count":len(early_daily),
        "early_observation_daily_codes":[item["code"] for item in early_daily],
        "early_observation_round_count":len(early_qualifying),
        "early_observation_confirmed_count":len(early_confirmed),
        "early_observation_confirmed_codes":[item["code"] for item in early_confirmed],
        "early_observation_confirmation_counts":early_counts,
        "early_observation_error":early_error,
        "early_observation_rejected_reasons":dict(early_rejected),
        "required_score_dates":expected_score_dates,
        "rejected_reasons":dict(rejected),
    }
    HEALTH_PATH.parent.mkdir(parents=True,exist_ok=True)
    temporary = HEALTH_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(health,ensure_ascii=False,indent=2),encoding="utf-8")
    os.replace(temporary,HEALTH_PATH)
    print(
        f"{now:%Y-%m-%d %H:%M:%S} MQTT前100={len(codes)} "
        f"本轮={len(qualifying)} 连续确认={len(confirmed)}"
    )
    return confirmed


def scan_once(*,now: datetime | None=None,pro=None,notify: bool=True) -> list[dict]:
    now = _exchange_time(now) if now is not None else datetime.now(EXCHANGE_TZ)
    pro=pro or get_proxy()
    expected_score_dates=completed_trade_dates(pro,now,count=5)
    signal_date=expected_score_dates[-1]
    targets,ab_run=load_authoritative_targets(signal_date)
    codes=[row["code"] for row in targets]
    names={row["code"]:row["name"] for row in targets}
    ab_ranks={row["code"]:float(row["ab_ranking_score"]) for row in targets}
    history=load_v52_history(codes)
    quotes=load_quotes(codes,pro=pro)
    l2=load_l2_evidence(codes,now)
    candidates=[]; rejected=defaultdict(int)
    for code in codes:
        candidate,failures=evaluate_candidate(
            code=code,name=names.get(code) or code,
            history=history.get(code,[]),quote=quotes.get(code),
            l2=l2.get(code),now=now,
            required_score_dates=expected_score_dates,
        )
        if candidate:
            candidate["ranking_score"]=ab_ranks[code]
            candidates.append(candidate)
        else:
            for failure in failures: rejected[failure]+=1
    candidates.sort(key=lambda item:(-item["ranking_score"],item["code"]))
    # No intraday admission gate: every completed daily AB candidate is
    # immediately publishable. L2 fields above are diagnostic context only.
    confirmed = list(candidates)
    holding_count = load_active_holding_count()
    execution_ready_count = 0
    execution_blocked_codes = []
    for rank,item in enumerate(confirmed,start=1):
        position_plan = build_position_plan(
            holding_count=holding_count,candidate_rank=rank,
        )
        try:
            entry_plan = build_entry_reference(
                pro,item["code"],item["close"],now.date(),
            )
            risk_plan_error = None
        except Exception as exc:
            entry_plan = None
            risk_plan_error = str(exc)
            rejected["risk_plan"] += 1
        execution_ready = bool(entry_plan and position_plan["actionable"])
        if execution_ready:
            execution_ready_count += 1
        else:
            execution_blocked_codes.append(item["code"])
        item["candidate_rank"]=rank
        item["execution_ready"]=execution_ready
        item["position_plan"]=position_plan
        item["entry_plan"]=entry_plan
        item["risk_plan_error"]=risk_plan_error
    if notify:
        for item in confirmed:
            rank=item["candidate_rank"]
            scores="→".join(f"{value:g}" for value in item["scores"])
            position_plan=item["position_plan"]
            entry_plan=item["entry_plan"]
            risk_plan_error=item["risk_plan_error"]
            execution_ready=item["execution_ready"]
            if "l2_missing" in item["intraday_warnings"]:
                l2_text="盘中L2：当前未取得有效数据（不参与AB准入判断）\n"
            else:
                l2_text=(
                    f"盘中L2参考：买方金额占比{item['buy_ratio']:.1%}｜"
                    f"大单净{item['big_net']/10000:+.0f}万\n"
                    f"最近5分钟净流入：{item['net_5m']/10000:+.0f}万\n"
                )
            if entry_plan is None:
                execution_text=(
                    "执行状态：暂不可建仓——20日波动样本不足，无法生成可靠止损/止盈。\n"
                    f"数据原因：{risk_plan_error}\n"
                )
            elif not position_plan["actionable"]:
                execution_text=(
                    f"执行状态：候补；当前持仓{holding_count}只，组合最多"
                    f"{MAX_PORTFOLIO_POSITIONS}只，本轮无新增槽位。\n"
                    f"候补价格：{entry_plan['entry_low']:.2f}～{entry_plan['entry_high']:.2f}，"
                    "高于上沿不追。\n"
                )
            else:
                execution_text=(
                    f"执行状态：可执行建仓计划（{position_plan['priority_label']}）\n"
                    f"参考买入区间：{entry_plan['entry_low']:.2f}～{entry_plan['entry_high']:.2f}；"
                    "高于上沿不追，跌破下沿后须重新复核。\n"
                    f"建议仓位：总资金{position_plan['position_pct']:.0f}%起始仓；"
                    f"组合最多{MAX_PORTFOLIO_POSITIONS}只。\n"
                    f"预计持有：通常{TYPICAL_HOLD_SESSIONS[0]}～"
                    f"{TYPICAL_HOLD_SESSIONS[1]}个交易日，最长"
                    f"{entry_plan['max_hold_sessions']}个交易日。\n"
                    f"硬止损：{entry_plan['hard_stop']:.2f}（约"
                    f"-{entry_plan['hard_stop_pct']:.1%}，触发即退出）。\n"
                    f"止盈：到{entry_plan['first_target']:.2f}（约"
                    f"+{entry_plan['arm_pct']:.1%}）启动移动止盈；之后从峰值回撤"
                    f"{entry_plan['trail_pct']:.1%}退出。\n"
                )
            text=(
                f"股票：{item['name']}({item['code']})\n"
                f"优先级：{position_plan['priority_label']}（正式AB共{len(confirmed)}只）\n"
                "AB盘后趋势与资金确认已经通过\n"
                f"v5.2：{scores}，当前{item['score']:.0f}分\n"
                f"位置：MA20 {item['pma20']:+.1f}%｜涨幅{item['pct']:+.1f}%\n"
                f"{l2_text}"
                f"{execution_text}"
                "退出顺序：硬止损、移动止盈、最长持有期，谁先触发按谁执行。"
            )
            enqueue_text(
                text,source="core_pool_opportunity_monitor",
                title=(
                    "🟢 AB确认·建仓执行计划"
                    if execution_ready else "🟡 AB确认·暂缓/候补"
                ),
                event_type=(
                    "entry_execution_plan"
                    if execution_ready else "entry_observation"
                ),
                severity="info",
                dedup_key=f"core-entry:{now.date()}:{item['code']}",
                cooldown_seconds=ALERT_COOLDOWN_SECONDS,
                max_age_seconds=10 * 60,
                metadata={
                    "code":item["code"],"score":item["score"],
                    "candidate_rank":rank,"execution_ready":execution_ready,
                    "recommended_position_pct":position_plan["position_pct"],
                    "entry_low":entry_plan["entry_low"] if entry_plan else None,
                    "entry_high":entry_plan["entry_high"] if entry_plan else None,
                    "hard_stop":entry_plan["hard_stop"] if entry_plan else None,
                    "first_target":entry_plan["first_target"] if entry_plan else None,
                    "typical_hold_sessions":list(TYPICAL_HOLD_SESSIONS),
                    "max_hold_sessions":entry_plan["max_hold_sessions"] if entry_plan else None,
                },
            )
    health={
        "updated_at":now.isoformat(timespec="seconds"),
        "mode":"daily_ab_direct_entry",
        "target_count":len(codes),"candidate_count":len(candidates),
        "candidate_codes":[item["code"] for item in candidates],
        "confirmed_count":len(confirmed),
        "confirmed_codes":[item["code"] for item in confirmed],
        "confirmation_counts":{},
        "intraday_admission_gate":False,
        "active_holding_count":holding_count,
        "max_portfolio_positions":MAX_PORTFOLIO_POSITIONS,
        "base_position_pct":BASE_POSITION_PCT,
        "execution_ready_count":execution_ready_count,
        "execution_blocked_codes":execution_blocked_codes,
        "required_score_dates":expected_score_dates,
        "ab_signal_date":signal_date,
        "ab_published_count":int(ab_run["candidate_count"]),
        "rejected_reasons":dict(rejected),
    }
    HEALTH_PATH.parent.mkdir(parents=True,exist_ok=True)
    temporary=HEALTH_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(health,ensure_ascii=False,indent=2),encoding="utf-8")
    os.replace(temporary,HEALTH_PATH)
    print(
        f"{now:%Y-%m-%d %H:%M:%S} 核心池{len(codes)}只 "
        f"初筛{len(candidates)}只 严格复核{len(confirmed)}只"
    )
    for item in candidates:
        print(
            f"  {item['code']} {item['name']} v5.2={item['score']:.0f} "
            f"B金额={item['buy_ratio']:.1%} 5m={item['net_5m']/10000:+.0f}万"
        )
    return candidates


def main() -> int:
    if sys.stdout is not None and hasattr(sys.stdout,"reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8",write_through=True)
    print("核心池建仓机会盯盘 v1.0")
    while True:
        now=datetime.now(EXCHANGE_TZ)
        hm=now.hour*100+now.minute
        if now.weekday()>=5 or hm<930 or 1130<=hm<1300 or hm>=1500:
            time.sleep(30)
            continue
        try:
            scan_once(now=now)
        except Exception as exc:
            print(f"{now:%Y-%m-%d %H:%M:%S} 扫描失败: {exc}",file=sys.stderr)
        time.sleep(INTERVAL_SECONDS)


def run_top100_main() -> int:
    """Run the production daily-AB execution lane.

    The scheduled task historically called ``scan_mqtt_pool_once`` here,
    which made clean L2 evidence and two consecutive rounds a mandatory
    admission gate.  The audited replay showed that this delayed-entry lane
    materially underperformed next-session daily AB execution.  Keep the
    top-100/L2 scanner available for diagnostics, but do not route production
    entry alerts through it.
    """
    if sys.stdout is not None and hasattr(sys.stdout,"reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8",write_through=True)
    guard = SingleInstance()
    try:
        guard.acquire()
    except AlreadyRunning as exc:
        print(str(exc))
        return 0
    print("日线AB建仓机会盯盘 v3.0（L2仅作风险背景）")
    try:
        while True:
            now=datetime.now(EXCHANGE_TZ)
            hm=now.hour*100+now.minute
            if hm>=1505:
                return 0
            if now.weekday()>=5 or hm<930 or 1130<=hm<1300 or hm>=1500:
                time.sleep(30)
                continue
            try:
                scan_once(now=now)
            except Exception as exc:
                print(f"{now:%Y-%m-%d %H:%M:%S} 扫描失败: {exc}",file=sys.stderr)
            time.sleep(INTERVAL_SECONDS)
    finally:
        guard.release()


if __name__=="__main__":
    raise SystemExit(run_top100_main())
