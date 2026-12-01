"""Daily ClickHouse flow tags stored in PostgreSQL watchlist."""
from __future__ import annotations

from core.business_store import (
    active_watchlist_pairs,
    update_watchlist_flow_tags,
)
from youzi.micro.ch import query as chq


def run() -> int:
    ranked = []
    for code, name in active_watchlist_pairs():
        table = "ngts_tick" if code.startswith("6") else "trans"
        amount = "Price*Volume" if code.startswith("6") else "TradePrice*TradeVolume"
        event_filter = "TickType='T'" if code.startswith("6") else "ExecType='1'"
        try:
            rows = chq(
                f"SELECT sumIf({amount},BuyNo>SellNo)/1e8-"
                f"sumIf({amount},BuyNo<SellNo)/1e8 FROM {table} "
                "PREWHERE TradeDate>=addDays(today(),-30) "
                f"WHERE SecurityID='{code}' AND {event_filter} "
                "AND BuyNo>0 AND SellNo>0 AND BuyNo!=SellNo"
            )
            net = float(rows[0][0] or 0) if rows and rows[0] else 0
            ranked.append((net, code, name))
        except Exception:
            continue
    ranked.sort(reverse=True)
    updates = []
    for net, code, _ in ranked[:20]:
        if net > 5:
            updates.append(("🔥热钱" if net > 20 else "💵流入", net, code))
    for net, code, _ in ranked[-10:]:
        if net < -10:
            updates.append(("⚠️流出", net, code))
    update_watchlist_flow_tags(updates)
    return len(updates)


if __name__ == "__main__":
    print(f"Flow tags: {run()} stocks")
