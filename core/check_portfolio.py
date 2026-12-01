"""Print PostgreSQL portfolio and watchlist state."""
from core.l2_pg import fetchall


def main():
    rows = fetchall(
        """
        SELECT h.code,h.name,h.quantity,h.cost_price,h.ts
        FROM holdings h
        JOIN (
          SELECT code,MAX(ts) max_ts FROM holdings
          WHERE quantity>0 GROUP BY code
        ) latest ON latest.code=h.code AND latest.max_ts=h.ts
        WHERE h.quantity>0 ORDER BY h.code
        """
    )
    print(f"\n持仓数量: {len(rows)}")
    for row in rows:
        print(row)
    watchlist = fetchall(
        "SELECT code,name FROM watchlist ORDER BY code"
    )
    print("\n=== 监控股票池 ===")
    for code, name in watchlist:
        print(f"{code}: {name}")


if __name__ == "__main__":
    main()
