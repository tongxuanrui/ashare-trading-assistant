"""Fast intraday L2 sample query backed by PostgreSQL/TimescaleDB."""
from core.l2_pg import fetchall


def live_l2(bare: str, trade_date: str, sample_size: int = 5000):
    """Return (large buy, large sell, small buy, small sell), in 万元."""
    rows = fetchall(
        """
        SELECT buy_no,sell_no,trade_price,trade_volume
        FROM l2_trans
        WHERE code=%s AND trade_date=%s
        ORDER BY trade_time DESC
        LIMIT %s
        """,
        (bare.split(".", 1)[0], trade_date, int(sample_size)),
    )
    big_buy = big_sell = small_buy = small_sell = 0.0
    for buy_no, sell_no, price, volume in rows:
        amount = price * volume / 10000
        if buy_no > sell_no:
            if volume >= 100:
                big_buy += amount
            else:
                small_buy += amount
        elif buy_no < sell_no:
            if volume >= 100:
                big_sell += amount
            else:
                small_sell += amount
    return big_buy, big_sell, small_buy, small_sell
