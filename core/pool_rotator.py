"""Daily watchlist tier rotation stored in PostgreSQL."""
from __future__ import annotations

from core.business_store import active_watchlist
from core.l2_pg import connection, fetchall
from youzi.micro.ch import query as chq


def run():
    pool = active_watchlist()
    moves = []
    with connection() as conn:
        with conn.cursor() as cur:
            for item in pool:
                code, name = item["code"], item.get("name") or ""
                table = "ngts_tick" if code.startswith("6") else "trans"
                amount = (
                    "Price*Volume" if code.startswith("6")
                    else "TradePrice*TradeVolume"
                )
                def net(days):
                    row = chq(
                        f"SELECT sumIf({amount},BuyNo>SellNo)/1e8-"
                        f"sumIf({amount},BuyNo<SellNo)/1e8 FROM {table} "
                        f"WHERE SecurityID='{code}' "
                        f"AND TradeDate>=addDays(today(),-{days})"
                    )
                    return float(row[0][0] or 0) if row and row[0] else 0
                ch10, ch3 = net(10), net(3)
                new_tier = (
                    "analyze" if ch10 > 0 and ch3 > 0
                    else ("candidate" if ch3 > 0 else "subscribe")
                )
                old_tier = item.get("pool_tier")
                if new_tier != old_tier:
                    cur.execute(
                        "UPDATE watchlist SET pool_tier=%s WHERE code=%s",
                        (new_tier, code),
                    )
                    moves.append((code, name, old_tier, new_tier))
    counts = dict(fetchall(
        "SELECT pool_tier,COUNT(*) FROM watchlist "
        "WHERE is_active=true GROUP BY pool_tier"
    ))
    return moves, counts


if __name__ == "__main__":
    moved, counts = run()
    print(
        f"池子轮动完成: 分析={counts.get('analyze',0)} "
        f"候选={counts.get('candidate',0)} "
        f"订阅={counts.get('subscribe',0)}"
    )
    print(f"变动{len(moved)}只")
