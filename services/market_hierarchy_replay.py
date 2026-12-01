"""No-lookahead replay for the shadow market hierarchy labels."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean

from core.l2_pg import fetchall_dict
from core.market_hierarchy import build_hierarchy_snapshot

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "market_hierarchy" / "replay_latest.json"


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
    temporary.replace(path)


def replay_dates(limit: int) -> list:
    rows = fetchall_dict(
        """SELECT DISTINCT trade_date FROM l2_feature_runs
           WHERE source_type='ClickHouse' AND scope='FULL_MARKET'
             AND status='ready' AND complete_ratio>=0.96
           ORDER BY trade_date DESC LIMIT %s""", (max(10, limit + 5),)
    )
    return [row["trade_date"] for row in reversed(rows)]


def future_returns(codes: list[str], dates: list) -> dict:
    rows = fetchall_dict(
        """SELECT DISTINCT ON (trade_date,code) trade_date,code,pct_chg
           FROM stock_l2_daily_features
           WHERE source_type='ClickHouse' AND completeness_status='COMPLETE'
             AND code=ANY(%s) AND trade_date=ANY(%s)
           ORDER BY trade_date,code,is_official DESC,calculated_at DESC""",
        (codes, dates),
    )
    return {(row["code"], row["trade_date"]): float(row["pct_chg"] or 0) for row in rows}


def summarize(values: list[float]) -> dict:
    if not values:
        return {"samples": 0, "win_rate": None, "mean_return_pct": None}
    return {"samples": len(values),
            "win_rate": round(sum(value > 0 for value in values) / len(values), 4),
            "mean_return_pct": round(mean(values), 4)}


def compounded(values: list[float]) -> float:
    equity = 1.0
    for value in values:
        equity *= 1.0 + value / 100.0
    return (equity - 1.0) * 100.0


def horizon_summary(
    groups: dict[str, dict[int, list[float]]],
    dates: dict[str, dict[int, set]],
) -> dict:
    return {
        key: {str(horizon): {
                    **summarize(values),
                    "independent_dates": len(dates[key][horizon]),
                }
              for horizon, values in sorted(by_horizon.items())}
        for key, by_horizon in sorted(groups.items())
    }


def run(limit: int = 40) -> dict:
    dates = replay_dates(limit)
    snapshots = [build_hierarchy_snapshot(day) for day in dates[:-1]]
    codes = sorted({row["code"] for snap in snapshots for row in snap["stocks"]})
    returns = future_returns(codes, dates)
    lanes: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    market_states: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    sector_states: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    lane_dates: dict[str, dict[int, set]] = defaultdict(lambda: defaultdict(set))
    market_dates: dict[str, dict[int, set]] = defaultdict(lambda: defaultdict(set))
    sector_dates: dict[str, dict[int, set]] = defaultdict(lambda: defaultdict(set))
    all_locked: dict[int, list[float]] = defaultdict(list)
    benchmark_dates: dict[int, set] = defaultdict(set)
    index = {day: offset for offset, day in enumerate(dates)}
    for snapshot in snapshots:
        day = snapshot["trade_date"]
        offset = index[day]
        if offset + 1 >= len(dates):
            continue
        daily_market_values: dict[int, list[float]] = defaultdict(list)
        for stock in snapshot["stocks"]:
            for horizon in (1, 3, 5):
                future_dates = dates[offset + 1:offset + horizon + 1]
                values = [returns.get((stock["code"], future_day)) for future_day in future_dates]
                if len(values) != horizon or any(value is None for value in values):
                    continue
                value = compounded(values)
                lanes[stock["lane"]][horizon].append(value)
                lane_dates[stock["lane"]][horizon].add(day)
                all_locked[horizon].append(value)
                benchmark_dates[horizon].add(day)
                sector_states[stock.get("sector_regime") or "unknown"][horizon].append(value)
                sector_dates[stock.get("sector_regime") or "unknown"][horizon].add(day)
                daily_market_values[horizon].append(value)
        for horizon, values in daily_market_values.items():
            market_states[snapshot["market"]["regime"]][horizon].append(mean(values))
            market_dates[snapshot["market"]["regime"]][horizon].add(day)
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "date_count": len(snapshots),
        "first_date": snapshots[0]["trade_date"] if snapshots else None,
        "last_date": snapshots[-1]["trade_date"] if snapshots else None,
        "benchmark": {str(horizon): {
                          **summarize(values),
                          "independent_dates": len(benchmark_dates[horizon]),
                      }
                      for horizon, values in sorted(all_locked.items())},
        "stock_lanes": horizon_summary(lanes, lane_dates),
        "market_regimes": horizon_summary(market_states, market_dates),
        "sector_regimes": horizon_summary(sector_states, sector_dates),
        "limitations": [
            "current locked-pool membership is used for historical replay",
            "labels are computed after close and evaluated on next-session pct_chg",
            "shadow evidence only; no trading gate or probability claim",
        ],
    }
    atomic_json(OUTPUT, payload)
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=40)
    args = parser.parse_args()
    print(json.dumps(run(args.days), ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
