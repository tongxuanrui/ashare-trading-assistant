"""L2 buy/sell radar backed only by PostgreSQL."""
from __future__ import annotations

import time
from datetime import date

from core.l2_pg import fetchall
from core.mqtt_config import get_subscription_snapshot


def scan(trade_date: str | None = None) -> list[tuple[str, float]]:
    td = trade_date or date.today().isoformat()
    codes = list(get_subscription_snapshot().stocks)
    if not codes:
        return []
    rows = fetchall(
        """
        SELECT code,
               COUNT(*) FILTER (WHERE buy_no > sell_no) AS buy_count,
               COUNT(*) FILTER (WHERE buy_no < sell_no) AS sell_count
        FROM l2_trans
        WHERE trade_date=%s AND code=ANY(%s)
        GROUP BY code
        """,
        (td, codes),
    )
    result = []
    for code, buy_count, sell_count in rows:
        total = int(buy_count or 0) + int(sell_count or 0)
        if total > 200:
            result.append((code, int(buy_count or 0) / total * 100))
    return sorted(result, key=lambda item: -item[1])


if __name__ == "__main__":
    started = time.time()
    results = scan()
    print(f"{len(results)} stocks, elapsed={time.time() - started:.1f}s")
    for code, buy_pct in results[:15]:
        tag = ">>" if buy_pct > 55 else ".." if buy_pct > 53 else ""
        print(f"{code} buy={buy_pct:.0f}% {tag}")
