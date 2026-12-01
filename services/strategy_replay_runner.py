# -*- coding: utf-8 -*-
"""No-lookahead daily replay for bullish-trend rule variants."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.l2_pg import fetchall_dict
from core.tushare_proxy import get_proxy

STATE = ROOT / "data" / "strategy_replay" / "backfill_progress.json"
OUTPUT = ROOT / "data" / "strategy_replay" / "replay_results_60d.json"


def load_inputs():
    progress = json.loads(STATE.read_text(encoding="utf-8"))
    dates = progress["target_dates"]
    codes = [r["code"] for r in fetchall_dict(
        "SELECT code FROM pool_locked_codes WHERE enabled ORDER BY priority,code"
    )]
    scores = fetchall_dict(
        """SELECT DISTINCT ON (split_part(stock_code,'.',1),
                               (v5_raw_json->>'l2_date')::date)
           split_part(stock_code,'.',1) code,
           (v5_raw_json->>'l2_date')::date d,v5_score,
           (v5_raw_json->>'pma20')::double precision pma20,
           COALESCE((v5_raw_json->>'pct_chg')::double precision,0) pct
           FROM analysis_trail
           WHERE pipeline_version='v5.2_daily_snapshot'
             AND split_part(stock_code,'.',1)=ANY(%s)
             AND v5_raw_json ? 'pma20'
           ORDER BY split_part(stock_code,'.',1),
                    (v5_raw_json->>'l2_date')::date,ts DESC,id DESC""",
        (codes,),
    )
    l2 = fetchall_dict(
        """SELECT trade_date d,code,buy_amount_ratio,big_net_300k,
                  super_net_1m,completeness_status
           FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date=ANY(%s::date[])""",
        (codes, [datetime.strptime(x, "%Y%m%d").date() for x in dates]),
    )
    membership = fetchall_dict(
        """SELECT trade_date d,stock_code code,sector_code
           FROM sector_stock_membership_daily
           WHERE sector_type='tushare_industry'
             AND stock_code=ANY(%s)
             AND trade_date=ANY(%s::date[])""",
        (codes, [datetime.strptime(x, "%Y%m%d").date() for x in dates]),
    )
    sectors = fetchall_dict(
        """SELECT trade_date d,sector_code,sector_rank,positive_member_ratio,
                  inflow_days_3d
           FROM sector_l2_daily_features_current
           WHERE source_type='ClickHouse'
             AND sector_type='tushare_industry'
             AND trade_date=ANY(%s::date[])""",
        ([datetime.strptime(x, "%Y%m%d").date() for x in dates],),
    )
    return dates, codes, scores, l2, membership, sectors


def market_prices(dates):
    pro = get_proxy()
    result = defaultdict(dict)
    for d in dates:
        frame = pro.daily(
            trade_date=d,
            fields="ts_code,trade_date,close,high,low",
        )
        if frame is None:
            continue
        for row in frame.to_dict("records"):
            result[str(row["ts_code"])[:6]][d] = {
                k: float(row[k]) for k in ("close", "high", "low")
            }
    return result


def metrics(signals, dates, prices):
    index = {d: i for i, d in enumerate(dates)}
    for signal in signals:
        i, code = index[signal["date"]], signal["code"]
        entry = prices.get(code, {}).get(signal["date"], {}).get("close")
        signal["returns"] = {}
        if not entry:
            continue
        future = []
        for horizon in (1, 3, 5):
            if i + horizon < len(dates):
                close = prices.get(code, {}).get(dates[i + horizon], {}).get("close")
                if close:
                    signal["returns"][str(horizon)] = (close / entry - 1) * 100
        for j in range(i + 1, min(len(dates), i + 6)):
            row = prices.get(code, {}).get(dates[j])
            if row:
                future.append(row)
        signal["mae_5d"] = min(
            ((x["low"] / entry - 1) * 100 for x in future), default=None
        )
        signal["mfe_5d"] = max(
            ((x["high"] / entry - 1) * 100 for x in future), default=None
        )
    summary = {}
    for variant in sorted({x["variant"] for x in signals}):
        rows = [x for x in signals if x["variant"] == variant]
        active_days = len({x["date"] for x in rows})
        replay_days = max(0, len(dates) - 9)
        item = {
            "signals": len(rows), "active_days": active_days,
            "zero_candidate_days": replay_days - active_days,
            "zero_candidate_rate": (
                (replay_days - active_days) / replay_days if replay_days else None
            ),
        }
        for h in ("1", "3", "5"):
            vals = [x["returns"][h] for x in rows if h in x["returns"]]
            wins = sum(v for v in vals if v > 0)
            losses = abs(sum(v for v in vals if v < 0))
            item[f"t{h}"] = {
                "n": len(vals),
                "win_rate": sum(v > 0 for v in vals) / len(vals) if vals else None,
                "mean": statistics.fmean(vals) if vals else None,
                "median": statistics.median(vals) if vals else None,
                "profit_factor": wins / losses if losses else None,
            }
        by_day = defaultdict(list)
        for row in rows:
            if "1" in row["returns"]:
                by_day[row["date"]].append(row["returns"]["1"])
        equity = peak = 1.0
        max_drawdown = 0.0
        for d in sorted(by_day):
            equity *= 1 + statistics.fmean(by_day[d]) / 100
            peak = max(peak, equity)
            max_drawdown = min(max_drawdown, equity / peak - 1)
        item["t1_equal_weight_max_drawdown"] = max_drawdown * 100
        item["t1_equal_weight_total_return"] = (equity - 1) * 100
        maes = [x["mae_5d"] for x in rows if x.get("mae_5d") is not None]
        item["mean_mae_5d"] = statistics.fmean(maes) if maes else None
        summary[variant] = item
    return summary


def main():
    dates, codes, score_rows, l2_rows, memberships, sector_rows = load_inputs()
    iso = {x: datetime.strptime(x, "%Y%m%d").date() for x in dates}
    score = {(r["code"], r["d"]): r for r in score_rows}
    l2 = {(r["code"], r["d"]): r for r in l2_rows}
    member = {(r["code"], r["d"]): r["sector_code"] for r in memberships}
    sector = {(r["sector_code"], r["d"]): r for r in sector_rows}
    sector_count = defaultdict(int)
    for r in sector_rows:
        sector_count[r["d"]] += 1
    funnel = defaultdict(lambda: defaultdict(int))
    signals = []
    for idx in range(4, len(dates) - 5):
        d, prior3, prior5 = dates[idx], dates[idx-2:idx+1], dates[idx-4:idx+1]
        day = iso[d]
        for code in codes:
            funnel[d]["pool"] += 1
            s3 = [score.get((code, iso[x])) for x in prior3]
            s5 = [score.get((code, iso[x])) for x in prior5]
            f3 = [l2.get((code, iso[x])) for x in prior3]
            if not all(s3) or not all(f3) or not all(
                x["completeness_status"] == "COMPLETE" for x in f3
            ):
                funnel[d]["data_fail"] += 1
                continue
            funnel[d]["data_ok"] += 1
            vals3 = [float(x["v5_score"]) for x in s3]
            vals5 = [float(x["v5_score"]) for x in s5 if x]
            low = (
                abs(float(s3[-1]["pma20"])) <= 5
                and float(s3[-1]["pct"]) <= 5 and vals3[-1] >= 40
            )
            strict_trend = vals3[-1] >= vals3[-2] >= vals3[-3] and vals3[-1] > vals3[0]
            tolerant = (
                len(vals5) == 5 and vals5[-1] > vals5[0]
                and sum(b < a for a, b in zip(vals5, vals5[1:])) <= 1
                and min(b-a for a, b in zip(vals5, vals5[1:])) >= -8
            )
            big = [float(x["big_net_300k"] or 0) for x in f3]
            sup = [float(x["super_net_1m"] or 0) for x in f3]
            pg_flow = sum(big) > 0 and sum(x > 0 for x in big) >= 2
            strict_flow = sum(sup) > 0 and sum(x > 0 for x in sup) >= 2
            sec = sector.get((member.get((code, day)), day))
            sec_ok = bool(
                sec and sec["sector_rank"] <= max(1, sector_count[day] * .3)
                and float(sec["positive_member_ratio"] or 0) >= .55
                and int(sec["inflow_days_3d"] or 0) >= 2
            )
            gates = {"low": low, "trend": strict_trend, "flow": strict_flow}
            variants = {
                "strict": low and strict_trend and strict_flow,
                "trend_ab_strict_3d": low and strict_trend and strict_flow,
                "trend_ab_tolerant_5d": low and tolerant and strict_flow,
                "tolerant": low and tolerant and pg_flow,
                "pg_flow": low and strict_trend and pg_flow,
                "sector_resonance": low and tolerant and pg_flow and sec_ok,
                "near_miss": low and sum(not x for x in gates.values()) == 1,
            }
            for name, passed in variants.items():
                if passed:
                    signals.append({"date": d, "code": code, "variant": name})
                    funnel[d][name] += 1
    prices = market_prices(dates)
    summary = metrics(signals, dates, prices)
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "date_range": [dates[0], dates[-1]], "codes": len(codes),
        "signals": signals, "funnel": funnel, "summary": summary,
        "notes": [
            "close-to-close outcomes; no future data used in signal generation",
            "sector rotation is an inference, not traced cash identity",
        ],
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
