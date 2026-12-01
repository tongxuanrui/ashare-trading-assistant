# -*- coding: utf-8 -*-
"""Point-in-time sector-rotation overlay audit for ZB MA20 variants.

Daily stock membership and daily sector L2 features are joined as of the
signal date.  Signals execute next open and use the already-audited adaptive
profit target / hard stop / five-session exit.  No production scanner or
locked scoring engine is imported or modified.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from typing import Mapping, Sequence

from core.l2_pg import fetchall_dict
from services.zb_adaptive_ma20_audit import apply_variant, build_rows, chronological_split
from services.zb_adaptive_ma20_exit_audit import (
    OUTPUT as EXIT_OUTPUT,
    ROOT,
    execute_trade,
    trade_metric,
)


OUTPUT = ROOT / "data" / "strategy_replay" / "zb_sector_rotation_exit_audit.json"
REPORT = OUTPUT.with_suffix(".md")


def load_sector_context(codes: Sequence[str], dates: Sequence[str]) -> tuple[dict, dict, dict, dict]:
    sql_dates = [datetime.strptime(day, "%Y%m%d").date() for day in dates]
    memberships = fetchall_dict(
        """SELECT trade_date,stock_code,sector_code
           FROM sector_stock_membership_daily
           WHERE sector_type='tushare_industry'
             AND stock_code=ANY(%s) AND trade_date=ANY(%s::date[])""",
        (sorted(set(codes)), sql_dates),
    )
    sectors = fetchall_dict(
        """SELECT trade_date,sector_code,sector_name,sector_rank,
                  positive_member_ratio,big_net_ratio,inflow_days_3d,
                  inflow_days_5d,rank_change_1d,rank_change_3d,
                  leader_relative_strength,rotation_score,rotation_state,
                  completeness_status
           FROM sector_l2_daily_features_current
           WHERE source_type='ClickHouse'
             AND sector_type='tushare_industry'
             AND trade_date=ANY(%s::date[])""",
        (sql_dates,),
    )
    stocks = fetchall_dict(
        """SELECT trade_date,code,buy_amount_ratio,big_net_ratio,big_net_300k,
                  total_turnover,completeness_status
           FROM stock_l2_daily_features_current
           WHERE source_type='ClickHouse' AND code=ANY(%s)
             AND trade_date=ANY(%s::date[])""",
        (sorted(set(codes)), sql_dates),
    )
    member = {
        (str(row["stock_code"]), row["trade_date"].strftime("%Y%m%d")): str(row["sector_code"])
        for row in memberships
    }
    sector = {
        (str(row["sector_code"]), row["trade_date"].strftime("%Y%m%d")): row
        for row in sectors
    }
    sector_count = Counter(row["trade_date"].strftime("%Y%m%d") for row in sectors)
    stock = {
        (str(row["code"]), row["trade_date"].strftime("%Y%m%d")): row
        for row in stocks
    }
    return member, sector, dict(sector_count), stock


def sector_flags(value: Mapping | None, sector_count: int) -> dict[str, bool]:
    if not value or value.get("completeness_status") != "COMPLETE":
        return {
            "no_sector": True,
            "sector_not_weak": False,
            "sector_positive": False,
            "sector_moving_up": False,
            "sector_top30": False,
        }
    breadth = float(value.get("positive_member_ratio") or 0)
    big_ratio = float(value.get("big_net_ratio") or 0)
    inflow3 = int(value.get("inflow_days_3d") or 0)
    rank = int(value.get("sector_rank") or max(1, sector_count))
    change3 = int(value.get("rank_change_3d") or 0)
    leader = float(value.get("leader_relative_strength") or 0)
    positive = big_ratio > 0 and breadth >= .50 and inflow3 >= 2
    weak = big_ratio < 0 and breadth < .45 and inflow3 <= 1
    return {
        "no_sector": True,
        "sector_not_weak": not weak,
        "sector_positive": positive,
        "sector_moving_up": positive and change3 > 0,
        "sector_top30": (
            positive and rank <= max(1, int(sector_count * .30))
            and breadth >= .55 and leader >= 0
        ),
    }


def relative_flow_flags(stock: Mapping | None, sector: Mapping | None) -> dict[str, bool]:
    """Pre-declared stock-vs-sector hypotheses using signal-day data only."""
    complete = bool(stock and stock.get("completeness_status") == "COMPLETE")
    sector_complete = bool(sector and sector.get("completeness_status") == "COMPLETE")
    buy_ratio = float(stock.get("buy_amount_ratio") or 0) if complete else 0.0
    stock_big = float(stock.get("big_net_ratio") or 0) if complete else 0.0
    sector_big = float(sector.get("big_net_ratio") or 0) if sector_complete else 0.0
    positive = complete and buy_ratio >= .52 and stock_big > 0
    lead_gap = stock_big - sector_big
    sector_positive = sector_complete and sector_big > 0
    return {
        "stock_flow_positive": positive,
        "stock_leads_sector": positive and sector_complete and lead_gap >= .01,
        "stock_leads_before_sector_005": (
            positive and sector_complete and lead_gap >= .005 and not sector_positive
        ),
        "stock_leads_before_sector": (
            positive and sector_complete and lead_gap >= .01 and not sector_positive
        ),
        "stock_leads_before_sector_020": (
            positive and sector_complete and lead_gap >= .02 and not sector_positive
        ),
    }


def prepare(rows: Sequence[dict], ma20: str, member: Mapping, sector: Mapping,
            sector_count: Mapping, stock: Mapping) -> list[dict]:
    if ma20 == "fixed_5":
        candidates = apply_variant(rows, "fixed_5")
    elif ma20 == "fixed_10":
        candidates = apply_variant(
            rows, "fixed_10", model="fixed_band", fixed_limit=10.0
        )
    else:
        raise ValueError(ma20)
    output = []
    for row in candidates:
        day, code = row["signal_date"], row["code"]
        sector_code = member.get((code, day))
        context = sector.get((sector_code, day))
        row = dict(row)
        row["ma20_passed"] = bool(row["variants"].get(ma20))
        row["sector_code"] = sector_code
        row["sector"] = dict(context) if context else None
        row["sector_flags"] = sector_flags(context, int(sector_count.get(day, 0)))
        row["stock_l2"] = dict(stock.get((code, day))) if stock.get((code, day)) else None
        row["sector_flags"].update(relative_flow_flags(row["stock_l2"], context))
        output.append(row)
    return output


def simulate(rows: Sequence[dict], overlay: str, calendar: Sequence[str], prices: Mapping):
    selected = [row for row in rows if row["ma20_passed"] and row["sector_flags"][overlay]]
    trades = []
    for row in selected:
        trade = execute_trade(row, calendar, prices, exit_mode="immediate_target")
        if trade:
            trades.append(trade)
    result = trade_metric(trades)
    result["signals"] = len(selected)
    result["sector_context_coverage"] = (
        sum(row.get("sector") is not None for row in selected) / len(selected)
        if selected else None
    )
    return result, trades


def run(days: int = 60) -> dict:
    rows, coverage, context = build_rows(days, include_context=True)
    development, holdout, boundary = chronological_split(rows)
    codes = sorted({row["code"] for row in rows})
    member, sector, sector_count, stock = load_sector_context(codes, coverage["archive_dates"])
    overlays = (
        "no_sector", "sector_not_weak", "sector_positive",
        "sector_moving_up", "sector_top30",
        "stock_flow_positive", "stock_leads_sector", "stock_leads_before_sector",
        "stock_leads_before_sector_005", "stock_leads_before_sector_020",
    )
    results = {}
    details = {}
    for ma20 in ("fixed_5", "fixed_10"):
        prepared = {
            "development": prepare(development, ma20, member, sector, sector_count, stock),
            "holdout": prepare(holdout, ma20, member, sector, sector_count, stock),
            "full": prepare(rows, ma20, member, sector, sector_count, stock),
        }
        results[ma20] = {}
        for overlay in overlays:
            results[ma20][overlay] = {}
            for split in ("development", "holdout", "full"):
                metric, trades = simulate(
                    prepared[split], overlay, context["calendar"], context["prices"]
                )
                results[ma20][overlay][split] = metric
                if split == "holdout":
                    details[f"{ma20}_{overlay}_holdout"] = trades

    # Choose a sector overlay on development only. It must retain at least 35%
    # of baseline trades so a tiny lucky sample cannot win.
    choices = []
    for ma20 in ("fixed_5", "fixed_10"):
        baseline = results[ma20]["no_sector"]["development"]
        for overlay in overlays[1:]:
            item = results[ma20][overlay]["development"]
            eligible = (
                item["trades"] >= max(10, int(baseline["trades"] * .35))
                and item["mean_return_pct"] is not None
                and item["mean_return_pct"] >= baseline["mean_return_pct"]
                and item["profit_factor"] is not None
                and item["profit_factor"] >= baseline["profit_factor"]
            )
            choices.append({
                "ma20": ma20, "overlay": overlay,
                "eligible": eligible, "development": item,
            })
    selected = sorted(
        [item for item in choices if item["eligible"]],
        key=lambda item: (
            item["development"]["mean_return_pct"],
            item["development"]["profit_factor"],
            item["development"]["trades"],
        ), reverse=True,
    )
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "method": {
            "sector_membership": "point-in-time sector_stock_membership_daily",
            "sector_features": "same-day ClickHouse sector_l2_daily_features_current",
            "execution": "D+1 open; T+1; ATR target; hard stop; max five sessions",
            "future_data_in_signal": False,
            "rotation_is_inference": True,
        },
        "coverage": {
            **coverage,
            "holdout_boundary": boundary,
            "membership_rows": len(member),
            "sector_rows": len(sector),
            "stock_l2_rows": len(stock),
        },
        "development_choices": choices,
        "selected_on_development": selected[0] if selected else None,
        "results": results,
        "trade_details": details,
    }


def fmt(value, ratio=False) -> str:
    if value is None:
        return "—"
    return f"{float(value) * (100 if ratio else 1):.2f}%"


def write_report(payload: Mapping) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    lines = [
        "# 珍宝岛＋板块轮动叠加回测",
        "",
        "所有板块信息均使用信号日当时的成员关系和当日已完成特征；次日开盘执行。",
        "",
        "## 隔离验证集",
        "",
        "| MA20 | 板块过滤 | 交易数 | 胜率 | 单笔均值 | Profit Factor | 平均MAE |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for ma20, overlays in payload["results"].items():
        for overlay, splits in overlays.items():
            item = splits["holdout"]
            lines.append(
                f"| {ma20} | {overlay} | {item['trades']} | {fmt(item['win_rate'], True)} | "
                f"{fmt(item['mean_return_pct'])} | "
                f"{item['profit_factor'] if item['profit_factor'] is not None else '—'} | "
                f"{fmt(item['mean_mae_pct'])} |"
            )
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="ZB sector rotation overlay audit")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    payload = run(args.days)
    if not args.dry_run:
        write_report(payload)
    print(json.dumps({
        "coverage": payload["coverage"],
        "selected": payload["selected_on_development"],
        "results": payload["results"],
        "output": None if args.dry_run else str(OUTPUT),
    }, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
