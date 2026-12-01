# -*- coding: utf-8 -*-
"""珍宝岛模式：仅发布通过完整确认的 AB 候选。

本模块只编排已有数据，不修改、替代或重新计算 v5.2 核心评分。
"""
from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable, Mapping, Sequence


from core.business_store import active_watchlist_pairs
from core.ch_query_gateway import QueryPolicy, fetch_transaction_flow
from core.l2_pg import fetchall
from core.tushare_proxy import get_proxy


ROOT = Path(__file__).resolve().parents[1]
LATEST = ROOT / "data" / "v52_realtime" / "latest.json"
DAILY_ARCHIVE_DIR = ROOT / "data" / "v52_daily" / "archive"
CONFIRMED_SCORE_FLOOR = 60
MAX_ABS_PMA20 = 5.0
MAX_DAILY_PCT = 5.0
# ----- adaptive low gate (v2 experiment) -----
# per-stock thresholds derived from 60-day pma20 deviation volatility
ADAPTIVE_PMA20_FLOOR = 2.0   # minimum MA20 deviation % even for stable stocks
ADAPTIVE_PMA20_CEIL = 12.0   # maximum MA20 deviation % for volatile stocks
ADAPTIVE_SIGMA_MULT = 1.5    # threshold = mean_abs_dev * sigma_mult
ADAPTIVE_LOOKBACK = 60       # calendar days for ATR estimation
# -----------------------------------------------


def bare_code(value: object) -> str:
    return str(value or "").split(".")[0][:6]


def flow_security_id(code: str) -> str:
    code = bare_code(code)
    return code + (".XSHG" if code.startswith("6") else ".XSHE")


def chunks(values: Sequence[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(values), size):
        yield list(values[start:start + size])


def recent_trade_dates(pro, as_of: date | None = None, count: int = 3) -> list[str]:
    """Return the latest ``count`` open dates in chronological order."""
    as_of = as_of or date.today()
    start = as_of - timedelta(days=max(20, count * 5))
    frame = pro.trade_cal(
        exchange="SSE",
        start_date=start.strftime("%Y%m%d"),
        end_date=as_of.strftime("%Y%m%d"),
        is_open="1",
        fields="cal_date,is_open",
    )
    if frame is None or frame.empty:
        raise RuntimeError("无法取得交易日历，珍宝岛模式停止")
    values = sorted({str(value) for value in frame["cal_date"].tolist()})
    if len(values) < count:
        raise RuntimeError(f"交易日历不足：{len(values)}/{count}")
    return values[-count:]


def load_v52_snapshot(
    path: Path = LATEST,
    *,
    expected_trade_date: str | None = None,
    allow_degraded: bool = False,
) -> dict:
    """Load a completed v5.2 snapshot without touching the scoring engine."""
    if not path.exists():
        raise RuntimeError("v5.2正式快照不存在")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"v5.2快照无法读取：{exc}") from exc
    quality = payload.get("quality") or {}
    target = str(quality.get("target_trade_date") or "").replace("-", "")
    if expected_trade_date and target != expected_trade_date:
        raise RuntimeError(
            f"v5.2快照交易日不匹配：{target or 'unknown'} != {expected_trade_date}"
        )
    if not payload.get("results"):
        raise RuntimeError("v5.2快照没有评分结果")
    if not quality.get("quality_passed") and not allow_degraded:
        raise RuntimeError("v5.2快照未通过质量检查；拒绝用于珍宝岛正式筛选")
    return payload


def snapshot_code_quality_passed(payload: Mapping, code: str) -> bool:
    """Require the candidate's own evidence, not only global pool coverage."""
    quality = payload.get("quality") or {}
    per_code = quality.get("per_code") or {}
    evidence = per_code.get(bare_code(code)) or {}
    if evidence:
        return bool(evidence.get("passed"))
    # Historical archives created before per-code evidence was added still
    # expose both the failed-input list and the locked engine result list.
    normalized = bare_code(code)
    failed = {bare_code(value) for value in quality.get("failed_input_codes", [])}
    result_codes = {
        bare_code(value) for value in quality.get("result_codes", [])
    }
    return normalized not in failed and normalized in result_codes


def locked_pool_pairs() -> list[tuple[str, str]]:
    rows = fetchall(
        """SELECT code,name FROM pool_locked_codes
           WHERE enabled ORDER BY priority,code"""
    )
    return [(bare_code(code), str(name or code)) for code, name in rows]


def snapshot_path_for_date(trade_date: str, *, locked_pool: bool = False) -> Path:
    """Select the snapshot produced for the requested scan universe.

    A locked-pool snapshot has a different quality denominator from the full
    pool snapshot, so the two must not be silently interchanged.  ``LATEST``
    remains only a compatibility fallback; ``load_v52_snapshot`` will reject
    it when its market-data date does not match ``trade_date``.
    """
    prefix = "v52_locked" if locked_pool else "v52"
    archive = DAILY_ARCHIVE_DIR / f"{prefix}_{trade_date}_close.json"
    return archive if archive.exists() else LATEST


def load_daily_score_history(codes: Sequence[str], limit_days: int = 5) -> dict[str, list[dict]]:
    """Read one complete v5.2 observation per data trade date.

    Placeholder trail rows without ``pma20``/``l2_date`` are deliberately
    excluded.  ``ts`` is the run time and may fall on a later calendar day;
    the engine's ``l2_date`` is the score's actual market-data date.
    """
    normalized = sorted({bare_code(code) for code in codes if bare_code(code)})
    if not normalized:
        return {}
    rows = fetchall(
        """
        WITH complete AS (
          SELECT split_part(stock_code,'.',1) AS code,
                 v5_score,ts,id,
                 (v5_raw_json->>'l2_date')::date AS score_date
          FROM analysis_trail
          WHERE v5_score>0
            AND v5_raw_json ? 'pma20'
            AND COALESCE(v5_raw_json->>'l2_date','')
                ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND split_part(stock_code,'.',1)=ANY(%s)
        ),
        daily AS (
          SELECT code,v5_score,ts,score_date,
                 ROW_NUMBER() OVER (
                   PARTITION BY code,score_date
                   ORDER BY ts DESC,id DESC
                 ) AS rn
          FROM complete
        ),
        numbered AS (
          SELECT code,v5_score,score_date,
                 ROW_NUMBER() OVER (
                   PARTITION BY code ORDER BY score_date DESC
                 ) AS day_rank
          FROM daily WHERE rn=1
        )
        SELECT code,v5_score,score_date
        FROM numbered
        WHERE day_rank<=%s
        ORDER BY code,score_date
        """,
        (normalized, int(limit_days)),
    )
    output: dict[str, list[dict]] = defaultdict(list)
    for code, score, score_date in rows:
        output[str(code)].append(
            {"score": float(score), "trade_date": score_date.isoformat()}
        )
    return dict(output)


def merge_current_score(
    history: Sequence[Mapping],
    current_score: float,
    trade_date: str,
) -> list[dict]:
    """Upsert the current formal score into a chronological daily series."""
    by_date = {
        str(item["trade_date"])[:10]: {
            "trade_date": str(item["trade_date"])[:10],
            "score": float(item["score"]),
        }
        for item in history
        if item.get("trade_date") and item.get("score") is not None
    }
    normalized_date = datetime.strptime(trade_date.replace("-", ""), "%Y%m%d").date().isoformat()
    by_date[normalized_date] = {
        "trade_date": normalized_date,
        "score": float(current_score),
    }
    return [by_date[key] for key in sorted(by_date)][-5:]


def stable_score_trend(
    history: Sequence[Mapping],
    required_dates: Sequence[str] | None = None,
) -> dict:
    """Apply the original last-three rising intent to distinct chronological days."""
    values = [float(item["score"]) for item in history if item.get("score") is not None]
    dates = [str(item["trade_date"])[:10] for item in history if item.get("score") is not None]
    if len(values) < 3 or len(set(dates)) < 3:
        return {
            "rising": False,
            "scores": values,
            "dates": dates,
            "gain": 0.0,
            "reason": "少于3个有效交易日",
        }
    if required_dates:
        expected = [
            datetime.strptime(value.replace("-", ""), "%Y%m%d").date().isoformat()
            for value in required_dates
        ]
        if dates[-len(expected):] != expected:
            return {
                "rising": False,
                "scores": values,
                "dates": dates,
                "gain": 0.0,
                "reason": "评分没有覆盖最近连续交易日",
            }
    rising = (
        values[-1] >= values[-2] >= values[-3]
        and values[-1] > values[-3]
    )
    return {
        "rising": rising,
        "scores": values,
        "dates": dates,
        "gain": round(values[-1] - values[-3], 2),
        "reason": "最近3日不下降且最新分高于窗口起点" if rising else "评分未形成稳定上升",
    }


def collect_moneyflow(pro, codes: Sequence[str], dates: Sequence[str]) -> dict[str, dict]:
    """Collect extra-large-order amounts in 万元 for the requested dates."""
    wanted = set(codes)
    output: dict[str, dict] = defaultdict(dict)
    # Size-bucket buy/sell amounts classify the two order sides and are not
    # aggressor-side flow.  net_mf_amount is Tushare's active L2 net amount.
    fields = "ts_code,trade_date,net_mf_amount"
    for trade_date in dates:
        frame = pro.moneyflow(trade_date=trade_date, fields=fields)
        if frame is None or frame.empty:
            raise RuntimeError(f"Tushare moneyflow无数据：{trade_date}")
        for row in frame.to_dict("records"):
            code = bare_code(row.get("ts_code"))
            if code not in wanted:
                continue
            output[code][trade_date] = {
                "net": float(row.get("net_mf_amount") or 0),
            }
    return dict(output)


def improving_moneyflow(days: Mapping[str, Mapping], dates: Sequence[str]) -> dict:
    """Evaluate B-channel accumulation in true chronological order."""
    if any(trade_date not in days for trade_date in dates):
        return {"passed": False, "reason": "近3日资金数据不完整"}
    rows = [days[trade_date] for trade_date in dates]
    nets = [float(item["net"]) for item in rows]
    total = sum(nets)
    positive_days = sum(1 for value in nets if value > 0)
    passed = total > 0 and positive_days >= 2
    return {
        "passed": passed,
        "reason": "累计净流入、买方主导且净额改善" if passed else "B通道未同时满足",
        "nets": nets,
        "total": round(total, 2),
        "buy_days": positive_days,
        "sell_pressure_decay": nets[-1] >= nets[0],
    }


def collect_ch_main_flow(
    codes: Sequence[str],
    dates: Sequence[str],
    *,
    client=None,
    batch_size: int = 100,
) -> dict[str, dict[str, float]]:
    """Read per-trade million-yuan big-order net amounts from ClickHouse.

    Individual-stock direction must come from exchange ticks, not the
    cumulative ``share.flow`` snapshots.  Shanghai (including STAR) uses
    ``ngts_tick`` and rejects zero order numbers; Shenzhen (including ChiNext)
    uses ``trans``.  Both tables use bare six-digit SecurityID values.
    """
    normalized_dates = [
        datetime.strptime(value.replace("-", ""), "%Y%m%d").date().isoformat()
        for value in dates
    ]
    rows = fetch_transaction_flow(
        codes,
        normalized_dates,
        big_amount=1_000_000,
        client=client,
        policy=QueryPolicy(
            batch_size=min(max(1, batch_size), 25),
            max_execution_time=30,
            max_result_rows=max(1000, batch_size * 2),
        ),
    )
    output: dict[str, dict[str, float]] = defaultdict(dict)
    date_keys = dict(zip(normalized_dates, dates))
    for code, per_day in rows.items():
        for iso_date, item in per_day.items():
            output[code][date_keys[iso_date]] = float(item["big_net_amount"])
    return dict(output)


def confirming_ch_flow(days: Mapping[str, float], dates: Sequence[str]) -> dict:
    if any(trade_date not in days for trade_date in dates):
        return {"passed": False, "reason": "CH近3日资金数据不完整"}
    nets = [float(days[trade_date]) for trade_date in dates]
    total = sum(nets)
    positive_days = sum(1 for value in nets if value > 0)
    passed = total > 0 and positive_days >= 2
    return {
        "passed": passed,
        "reason": "CH三日累计为正且至少2日流入" if passed else "CH资金未确认",
        "nets": nets,
        "total": round(total, 2),
        "positive_days": positive_days,
    }


def is_low_position_legacy(result: Mapping) -> bool:
    """Low means close to MA20 and not already extended on the day (fixed 5% v1)."""
    try:
        pma20 = float(result["pma20"])
        pct = float(result["pct_chg"])
    except (KeyError, TypeError, ValueError):
        return False
    return abs(pma20) <= MAX_ABS_PMA20 and pct <= MAX_DAILY_PCT


def compute_adaptive_thresholds(codes: Sequence[str]) -> dict[str, float]:
    """Derive per-stock MA20 deviation thresholds from 60-day volatility.

    For each stock, query the past ``ADAPTIVE_LOOKBACK`` calendar days of
    pma20 from ``analysis_trail``, compute the mean absolute deviation, and
    multiply by ``ADAPTIVE_SIGMA_MULT``.  Clamp between floor and ceiling.
    """
    normalized = sorted({bare_code(code) for code in codes if bare_code(code)})
    if not normalized:
        return {}
    rows = fetchall(
        """
        WITH recent AS (
          SELECT split_part(stock_code,'.',1) AS code,
                 (v5_raw_json->>'pma20')::float AS pma20,
                 (v5_raw_json->>'l2_date')::date AS score_date,
                 ROW_NUMBER() OVER (
                   PARTITION BY split_part(stock_code,'.',1)
                   ORDER BY (v5_raw_json->>'l2_date')::date DESC
                 ) AS rn
          FROM analysis_trail
          WHERE v5_raw_json ? 'pma20'
            AND COALESCE(v5_raw_json->>'l2_date','') ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND (v5_raw_json->>'l2_date')::date >= (CURRENT_DATE - INTERVAL '%s days')
            AND split_part(stock_code,'.',1) = ANY(%s)
        )
        SELECT code,
               AVG(ABS(pma20)) AS mean_abs,
               COUNT(*) AS n
        FROM recent
        WHERE rn <= 30
        GROUP BY code
        HAVING COUNT(*) >= 5
        """,
        (int(ADAPTIVE_LOOKBACK), normalized),
    )
    thresholds: dict[str, float] = {}
    for code, mean_abs, n in rows:
        raw = float(mean_abs) * ADAPTIVE_SIGMA_MULT
        thresholds[str(code)] = max(ADAPTIVE_PMA20_FLOOR, min(ADAPTIVE_PMA20_CEIL, raw))
    # fallback: fixed 5% for stocks without enough history
    for code in normalized:
        if code not in thresholds:
            thresholds[code] = MAX_ABS_PMA20
    return thresholds


def is_low_position_adaptive(result: Mapping, threshold: float | None = None) -> bool:
    """Low means close to MA20 using a personalised threshold."""
    try:
        pma20 = float(result["pma20"])
        pct = float(result["pct_chg"])
    except (KeyError, TypeError, ValueError):
        return False
    limit = float(threshold if threshold is not None else MAX_ABS_PMA20)
    return abs(pma20) <= limit and pct <= MAX_DAILY_PCT


# alias: use legacy as default; backtest switches to adaptive
is_low_position = is_low_position_legacy


def classify_candidate(score: float, a_trend: Mapping, low_position: bool) -> str | None:
    """Return only confirmed AB candidates; the former ZB early layer is off."""
    if (
        not low_position
        or not a_trend.get("rising")
        or score < CONFIRMED_SCORE_FLOOR
    ):
        return None
    return "AB"


def collect_quotes(pro, codes: Sequence[str]) -> dict[str, dict]:
    if not codes:
        return {}
    ts_codes = [
        f"{code}.SH" if code.startswith("6") else f"{code}.SZ"
        for code in codes
    ]
    frame = pro.rt_k(ts_code=",".join(ts_codes))
    if frame is None or frame.empty:
        raise RuntimeError("rt_k无有效行情，珍宝岛模式停止")
    output = {}
    for row in frame.to_dict("records"):
        code = bare_code(row.get("ts_code"))
        close = float(row.get("close") or 0)
        previous = float(row.get("pre_close") or 0)
        if not code or close <= 0 or previous <= 0:
            continue
        output[code] = {
            "close": close,
            "pct": (close / previous - 1) * 100,
        }
    return output


def _print_diagnostic(*, codes, names, scores, snapshot_rows, histories, dates, moneyflow, ch_main_flow, min_score, pool_size, prices=None):
    """Print per-stock filter breakdown for AB diagnostic mode."""
    rows = []
    a_cnt = b_cnt = ch_cnt = low_cnt = ag = 0
    for code in codes:
        sc = scores.get(code, 0)
        if sc < min_score:
            continue
        history = merge_current_score(histories.get(code, []), sc, dates[-1])
        at = stable_score_trend(history, required_dates=dates)
        bt = improving_moneyflow(moneyflow.get(code, {}), dates)
        ct = confirming_ch_flow(ch_main_flow.get(code, {}), dates)
        # Diagnostic output must use the same per-stock snapshot evidence as
        # the authoritative scan.  Passing the code string makes every stock
        # fail closed because pma20/pct_chg cannot be read from a string.
        low = is_low_position(snapshot_rows.get(code, {}))
        gates = sum([at.get('rising'), bt.get('passed'), ct.get('passed'), low])
        vals = [h['score'] for h in history[-3:] if 'score' in h]
        nets = [moneyflow.get(code, {}).get(d, {}).get('net', 0) for d in dates]
        rows.append((code, names.get(code, ''), sc, vals, at.get('rising'), bt.get('passed'), ct.get('passed'), low, nets, gates))
        if at.get('rising'): a_cnt += 1
        if bt.get('passed'): b_cnt += 1
        if ct.get('passed'): ch_cnt += 1
        if low: low_cnt += 1
        if gates >= 2: ag += 1
    rows.sort(key=lambda x: (-x[9], -x[2]))
    print(f'=== 珍宝岛诊断 v5.2>={min_score} | {" / ".join(dates)} | 池子{pool_size}只 ===')
    print(f'分项: A上升={a_cnt} 低位={low_cnt} B_Tushare={b_cnt} B_CH={ch_cnt} | >=2门={ag}只')
    for code, name, sc, vals, a, b, c, low, nets, g in rows:
        parts = []
        parts.append(f'score={sc}')
        if vals: parts.append('->'.join(f'{v:g}' for v in vals))
        parts.append(f'A={"Y" if a else "N"}')
        parts.append(f'low={"Y" if low else "N"}')
        parts.append(f'B={"Y" if b else "N"}')
        parts.append(f'CH={"Y" if c else "N"}')
        parts.append(f'[{g}/4]')
        parts.append(f'mf={"/".join(f"{n:+.0f}" for n in nets)}')
        print(f'  {code} {name}: {" ".join(parts)}')


def scan(
    *,
    as_of: date | None = None,
    allow_degraded: bool = False,
    top: int = 15,
    pro=None,
    ch_client=None,
    locked_pool: bool = False,
    persist: bool = False,
    diagnostic: bool = False,
    min_diag_score: float = 55.0,
) -> list[dict]:
    """Run the pool-level confirmed-AB scan and return structured candidates."""
    pro = pro or get_proxy()
    dates = recent_trade_dates(pro, as_of=as_of, count=3)
    snapshot = load_v52_snapshot(
        snapshot_path_for_date(dates[-1], locked_pool=locked_pool),
        expected_trade_date=dates[-1],
        allow_degraded=allow_degraded,
    )
    pool = locked_pool_pairs() if locked_pool else active_watchlist_pairs()
    codes = [bare_code(code) for code, _ in pool]
    names = {bare_code(code): name for code, name in pool}
    snapshot_rows = {
        bare_code(item.get("code")): item
        for item in snapshot.get("results", [])
        if bare_code(item.get("code"))
    }
    histories = load_daily_score_history(codes)
    moneyflow = collect_moneyflow(pro, codes, dates)
    ch_main_flow = collect_ch_main_flow(codes, dates, client=ch_client)
    quotes = collect_quotes(pro, codes)
    candidates = []
    for code in codes:
        current = snapshot_rows.get(code)
        quote = quotes.get(code)
        if not current or not quote:
            continue
        # A limit-up score is valid trend history but never a same-day entry.
        if current.get("execution_eligible") is False or current.get("limit_up"):
            continue
        if not allow_degraded and not snapshot_code_quality_passed(snapshot, code):
            continue
        current_l2_date = str(current.get("l2_date") or "").replace("-", "")
        if current_l2_date != dates[-1]:
            continue
        score = float(current.get("score") or 0)
        history = merge_current_score(histories.get(code, []), score, dates[-1])
        a_trend = stable_score_trend(history, required_dates=dates)
        b_trend = improving_moneyflow(moneyflow.get(code, {}), dates)
        ch_trend = confirming_ch_flow(ch_main_flow.get(code, {}), dates)
        low = is_low_position(current)
        mode = classify_candidate(score, a_trend, low)
        if not mode or not b_trend["passed"] or not ch_trend["passed"]:
            continue
        ranking_score = score + float(a_trend["gain"]) + b_trend["buy_days"] * 5
        candidates.append(
            {
                "mode": mode,
                "code": code,
                "name": names.get(code) or current.get("name") or "",
                "score": score,
                "score_gain": a_trend["gain"],
                "score_series": a_trend["scores"],
                "score_dates": a_trend["dates"],
                "close": quote["close"],
                "pct": quote["pct"],
                "pma20": float(current["pma20"]),
                "moneyflow_nets": b_trend["nets"],
                "moneyflow_total": b_trend["total"],
                "buy_days": b_trend["buy_days"],
                "sell_pressure_decay": b_trend["sell_pressure_decay"],
                "ch_main_nets": ch_trend["nets"],
                "ch_main_total": ch_trend["total"],
                "ch_positive_days": ch_trend["positive_days"],
                "ranking_score": ranking_score,
            }
        )
    candidates.sort(
        key=lambda item: (
            item["mode"] != "AB",
            -item["ranking_score"],
            item["code"],
        )
    )
    if diagnostic:
        prices = {code: quote["close"] for code, quote in quotes.items() if quote.get("close")}
        _print_diagnostic(
            codes=codes, names=names, scores={c: float(snapshot_rows[c].get("score") or 0) for c in codes if c in snapshot_rows},
            snapshot_rows=snapshot_rows, histories=histories, dates=dates, moneyflow=moneyflow,
            ch_main_flow=ch_main_flow, min_score=min_diag_score,
            pool_size=len(pool), prices=prices,
        )
        return candidates
    print("=== 珍宝岛模式 v5：仅AB确认候选 ===")
    print(f"交易日：{' / '.join(dates)}｜池子：{len(pool)}只｜候选：{len(candidates)}只")
    for item in candidates[: max(0, int(top))]:
        scores = "→".join(f"{value:g}" for value in item["score_series"])
        nets = "/".join(f"{value:+.0f}万" for value in item["moneyflow_nets"])
        ch_nets = "/".join(f"{value / 10000:+.0f}万" for value in item["ch_main_nets"])
        print(
            f"  {item['mode']} {item['code']} {item['name']}: "
            f"v5.2 {scores}｜MA20 {item['pma20']:+.1f}%｜"
            f"涨幅 {item['pct']:+.1f}%｜特大单 {nets}｜CH主力 {ch_nets}"
        )
    if not candidates:
        print("  无同时满足低位、A上升和B改善的候选")
    if persist:
        if not locked_pool:
            raise ValueError("authoritative AB publication requires locked_pool=True")
        from core.ab_candidate_store import publish_candidates
        publish_candidates(
            dates[-1], candidates, universe_count=len(pool),
            detail={
                "score_dates": dates,
                "snapshot_target": str(
                    (snapshot.get("quality") or {}).get("target_trade_date") or ""
                ),
                "allow_degraded": bool(allow_degraded),
            },
        )
    return candidates


def backtest_adaptive(
    as_of: date | None = None,
    lookback_days: int = 60,
    pro=None,
    ch_client=None,
) -> dict:
    """Compare v1 (fixed 5%) vs v2 (adaptive per-stock) over history."""
    import math
    from statistics import mean, stdev

    pro = pro or get_proxy()
    as_of = as_of or date.today()
    all_dates = recent_trade_dates(pro, as_of=as_of, count=lookback_days + 5)
    test_dates = [d for d in all_dates if d <= as_of.isoformat().replace('-', '')][-min(lookback_days, len(all_dates)):]

    results = {
        'dates': [],
        'legacy_count': [],
        'adaptive_count': [],
        'delta_count': [],
        'thresholds': {},
    }

    for trade_date in test_dates:
        try:
            snapshot = load_v52_snapshot(
                snapshot_path_for_date(trade_date, locked_pool=True),
                expected_trade_date=trade_date,
                allow_degraded=True,
            )
        except Exception:
            continue

        pool = locked_pool_pairs()
        codes = [bare_code(code) for code, _ in pool]
        snapshot_rows = {
            bare_code(item.get("code")): item
            for item in snapshot.get("results", [])
            if bare_code(item.get("code"))
        }

        dates_window = recent_trade_dates(
            pro,
            as_of=datetime.strptime(trade_date, "%Y%m%d").date(),
            count=3,
        )
        histories = load_daily_score_history(codes)
        moneyflow = collect_moneyflow(pro, codes, dates_window)
        ch_main_flow = collect_ch_main_flow(codes, dates_window, client=ch_client)

        # ----- v1 (legacy fixed 5%) -----
        legacy_candidates = 0
        for code in codes:
            current = snapshot_rows.get(code)
            if not current:
                continue
            if current.get("execution_eligible") is False or current.get("limit_up"):
                continue
            score = float(current.get("score") or 0)
            history_merged = merge_current_score(histories.get(code, []), score, dates_window[-1])
            a_trend = stable_score_trend(history_merged, required_dates=dates_window)
            b_trend = improving_moneyflow(moneyflow.get(code, {}), dates_window)
            ch_trend = confirming_ch_flow(ch_main_flow.get(code, {}), dates_window)
            low_legacy = is_low_position_legacy(current)
            if (
                a_trend.get("rising")
                and b_trend.get("passed")
                and ch_trend.get("passed")
                and low_legacy
                and score >= CONFIRMED_SCORE_FLOOR
            ):
                legacy_candidates += 1

        # ----- v2 (adaptive per-stock) -----
        thresholds = compute_adaptive_thresholds(codes)
        adaptive_candidates = 0
        for code in codes:
            current = snapshot_rows.get(code)
            if not current:
                continue
            if current.get("execution_eligible") is False or current.get("limit_up"):
                continue
            score = float(current.get("score") or 0)
            history_merged = merge_current_score(histories.get(code, []), score, dates_window[-1])
            a_trend = stable_score_trend(history_merged, required_dates=dates_window)
            b_trend = improving_moneyflow(moneyflow.get(code, {}), dates_window)
            ch_trend = confirming_ch_flow(ch_main_flow.get(code, {}), dates_window)
            low_adaptive = is_low_position_adaptive(current, thresholds.get(code))
            if (
                a_trend.get("rising")
                and b_trend.get("passed")
                and ch_trend.get("passed")
                and low_adaptive
                and score >= CONFIRMED_SCORE_FLOOR
            ):
                adaptive_candidates += 1

        results['dates'].append(trade_date)
        results['legacy_count'].append(legacy_candidates)
        results['adaptive_count'].append(adaptive_candidates)
        results['delta_count'].append(adaptive_candidates - legacy_candidates)
        if trade_date == test_dates[0] or trade_date == test_dates[-1]:
            results['thresholds'][trade_date] = {c: round(v, 1) for c, v in sorted(thresholds.items())}

    # summary stats
    deltas = results['delta_count']
    n_dates = max(len(deltas), 1)
    better_days = sum(1 for d in deltas if d > 0)
    worse_days = sum(1 for d in deltas if d < 0)
    same_days = sum(1 for d in deltas if d == 0)
    results['summary'] = {
        'total_days': n_dates,
        'better': better_days,
        'worse': worse_days,
        'same': same_days,
        'mean_delta': round(mean(deltas), 2) if deltas else 0,
        'max_delta': max(deltas) if deltas else 0,
        'min_delta': min(deltas) if deltas else 0,
        'avg_legacy': round(mean(results['legacy_count']), 1) if results['legacy_count'] else 0,
        'avg_adaptive': round(mean(results['adaptive_count']), 1) if results['adaptive_count'] else 0,
    }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="珍宝岛AB确认模式盘后选股")
    parser.add_argument("--as-of", help="截止日期 YYYY-MM-DD，默认今天")
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument(
        "--locked-pool", action="store_true",
        help="仅扫描启用的pool_locked_codes固定池",
    )
    parser.add_argument(
        "--allow-degraded",
        action="store_true",
        help="仅诊断时允许使用未通过质量门的v5.2快照",
    )
    parser.add_argument(
        "--publish", action="store_true",
        help="publish the locked-pool AB result to PostgreSQL for intraday confirmation",
    )
    parser.add_argument(
        "--diagnostic", action="store_true",
        help="show per-stock filter breakdown instead of candidate output",
    )
    parser.add_argument(
        "--min-score", type=float, default=55.0,
        help="minimum v5.2 score for diagnostic display (default 55)",
    )
    parser.add_argument(
        "--backtest", action="store_true",
        help="run adaptive low gate backtest (v2 experiment)",
    )
    parser.add_argument(
        "--lookback", type=int, default=60,
        help="backtest lookback days (default 60)",
    )
    args = parser.parse_args()
    as_of = datetime.strptime(args.as_of, "%Y-%m-%d").date() if args.as_of else None
    try:
        if args.backtest:
            import json as _json
            bt = backtest_adaptive(as_of=as_of, lookback_days=args.lookback)
            print(_json.dumps(bt, ensure_ascii=False, indent=2, default=str))
            return 0
        scan(
            as_of=as_of,
            allow_degraded=args.allow_degraded,
            top=args.top,
            locked_pool=args.locked_pool,
            persist=args.publish,
            diagnostic=args.diagnostic,
            min_diag_score=args.min_score,
        )
        return 0
    except Exception as exc:
        print(f"珍宝岛模式停止：{exc}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
