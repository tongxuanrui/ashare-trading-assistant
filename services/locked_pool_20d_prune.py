# -*- coding: utf-8 -*-
"""Evidence-first 20-trading-day audit for the manually locked pool.

This peripheral service never changes v5.2/v6.2 or selection thresholds.  It
only proposes weak fixed-pool members and soft-disables them when ``--apply``
is supplied.  Holdings and explicitly kept codes are always protected.
"""
from __future__ import annotations

import argparse
import json
import math

from core.l2_pg import fetchall_dict
from services.locked_pool_manager import remove_locked_stocks


def _finite(value, default=0.0) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def audit(keep: set[str]) -> dict:
    rows = fetchall_dict(
        """WITH complete_dates AS (
             SELECT DISTINCT trade_date FROM l2_feature_runs
             WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
               AND status='ready' AND complete_ratio>=0.96
             ORDER BY trade_date DESC LIMIT 20
           ), daily AS (
             SELECT DISTINCT ON (f.trade_date,f.code)
                    f.trade_date,f.code,f.pct_chg,f.net_active_amount,
                    f.big_net_300k
             FROM stock_l2_daily_features f
             JOIN complete_dates d USING(trade_date)
             JOIN pool_locked_codes l ON l.code=f.code AND l.enabled
             WHERE f.source_type='ClickHouse'
               AND f.completeness_status='COMPLETE'
             ORDER BY f.trade_date,f.code,f.is_official DESC,f.calculated_at DESC
           ), price_flow AS (
             SELECT code,count(*) AS day_count,
                    exp(sum(ln(greatest(0.01,1+coalesce(pct_chg,0)/100))))-1 AS return_20d,
                    count(*) FILTER(WHERE pct_chg>0) AS up_days,
                    sum(net_active_amount) FILTER(
                      WHERE trade_date IN (SELECT trade_date FROM complete_dates ORDER BY trade_date DESC LIMIT 5)
                    ) AS net_5d,
                    sum(big_net_300k) FILTER(
                      WHERE trade_date IN (SELECT trade_date FROM complete_dates ORDER BY trade_date DESC LIMIT 5)
                    ) AS big_net_5d,
                    count(*) FILTER(
                      WHERE trade_date IN (SELECT trade_date FROM complete_dates ORDER BY trade_date DESC LIMIT 5)
                        AND net_active_amount>0
                    ) AS flow_positive_days_5d
             FROM daily GROUP BY code
           ), scores AS (
             SELECT split_part(a.stock_code,'.',1) AS code,
                    (a.v5_raw_json->>'l2_date')::date AS score_date,
                    a.v5_score,
                    row_number() OVER(
                      PARTITION BY split_part(a.stock_code,'.',1)
                      ORDER BY (a.v5_raw_json->>'l2_date')::date DESC,a.ts DESC,a.id DESC
                    ) AS rn
             FROM analysis_trail a JOIN pool_locked_codes l
               ON l.code=split_part(a.stock_code,'.',1) AND l.enabled
             WHERE a.pipeline_version='v5.2_daily_snapshot'
               AND a.v5_score>0 AND a.v5_raw_json ? 'l2_date'
           ), score_agg AS (
             SELECT code,count(*) FILTER(WHERE rn<=5) AS score_days,
                    max(v5_score) FILTER(WHERE rn=1) AS latest_score,
                    regr_slope(v5_score::float,-rn::float) FILTER(WHERE rn<=5) AS score_slope
             FROM scores GROUP BY code
           ), holdings AS (
             SELECT DISTINCT split_part(code,'.',1) AS code
             FROM current_holdings WHERE shares>0
           )
           SELECT l.code,l.name,l.priority,l.reason,l.updated_at,
                  (h.code IS NOT NULL) AS is_holding,
                  p.day_count,p.return_20d,p.up_days,p.net_5d,p.big_net_5d,
                  p.flow_positive_days_5d,s.score_days,s.latest_score,s.score_slope
           FROM pool_locked_codes l
           LEFT JOIN holdings h USING(code)
           LEFT JOIN price_flow p USING(code)
           LEFT JOIN score_agg s USING(code)
           WHERE l.enabled ORDER BY l.priority,l.code"""
    )
    candidates = []
    review = []
    protected = []
    insufficient = []
    for row in rows:
        code = str(row["code"])
        day_count = int(row.get("day_count") or 0)
        if bool(row.get("is_holding")) or code in keep:
            protected.append({"code": code, "name": row.get("name"), "reason": "holding_or_explicit_keep"})
            continue
        if day_count < 20 or int(row.get("score_days") or 0) < 5:
            insufficient.append({"code": code, "name": row.get("name"), "day_count": day_count,
                                 "score_days": int(row.get("score_days") or 0)})
            continue
        return_20d = _finite(row.get("return_20d")) * 100
        latest_score = _finite(row.get("latest_score"))
        slope = _finite(row.get("score_slope"))
        net_5d = _finite(row.get("net_5d"))
        big_net_5d = _finite(row.get("big_net_5d"))
        positive_days = int(row.get("flow_positive_days_5d") or 0)
        flow_weak_votes = sum((net_5d <= 0, big_net_5d <= 0, positive_days <= 2))
        review.append({
            "code": code, "name": row.get("name"),
            "return_20d_pct": round(return_20d, 4),
            "up_days_20d": int(row.get("up_days") or 0),
            "latest_v52": latest_score, "v52_slope_5d": round(slope, 4),
            "net_5d": round(net_5d, 2), "big_net_5d": round(big_net_5d, 2),
            "flow_positive_days_5d": positive_days,
            "flow_weak_votes": flow_weak_votes,
        })
        # Fail only when price weakness, a fading score trend and at least two
        # independent flow observations agree.  A low 20-day return alone is
        # not enough: that can be the desired pre-breakout observation zone.
        weak = bool(
            return_20d <= 3.5
            and int(row.get("up_days") or 0) <= 11
            and latest_score <= 70
            and slope <= 0
            and flow_weak_votes >= 2
        )
        if weak:
            candidates.append({
                "code": code, "name": row.get("name"),
                "return_20d_pct": round(return_20d, 4),
                "up_days_20d": int(row.get("up_days") or 0),
                "latest_v52": latest_score, "v52_slope_5d": round(slope, 4),
                "net_5d": round(net_5d, 2), "big_net_5d": round(big_net_5d, 2),
                "flow_positive_days_5d": positive_days,
                "flow_weak_votes": flow_weak_votes,
            })
    candidates.sort(key=lambda item: (item["return_20d_pct"], item["v52_slope_5d"], item["code"]))
    review.sort(key=lambda item: (
        -int(item["v52_slope_5d"] <= 0),
        -item["flow_weak_votes"], item["return_20d_pct"], item["code"]
    ))
    return {
        "rule": "20d_return<=3.5% & up_days<=11 & v52<=70 & v52_slope<=0 & at_least_2_of(5d_net<=0,5d_big_net<=0,positive_flow_days<=2)",
        "locked_count": len(rows), "candidate_count": len(candidates),
        "candidates": candidates, "protected": protected,
        "insufficient_data": insufficient, "weakest_review": review[:20],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="append", default=[])
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    keep = {str(code).strip().split(".", 1)[0] for code in args.keep}
    result = audit(keep)
    if args.apply and result["candidates"]:
        result["removal"] = remove_locked_stocks(
            [item["code"] for item in result["candidates"]],
            reason="20d_multi_factor_weak_prune",
            reconcile=True,
        )
    result["applied"] = bool(args.apply)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
