# -*- coding: utf-8 -*-
"""
对账: 比对 SQLite(openclaw.db) 与 TimescaleDB(openclaw_l2) 的 L2 数据是否一致。
全程只读两边。用于:
  1) 双写验证: 某交易日 SQLite vs PG 行数/校验和是否对得上。
  2) 历史迁移验证: 迁移后每日是否完整。

用法:
  python compare_l2_sqlite_pg.py 2026-06-26            # 指定单日
  python compare_l2_sqlite_pg.py 2026-06-26 2026-06-25 # 多日
  python compare_l2_sqlite_pg.py                        # 不带参数=最近14天分区日期
"""
import sqlite3
import sys
import psycopg2
from core.local_secrets import get_l2_pg_dsn

SQLITE = "file:./data/openclaw.db?mode=ro"
PG_DSN = get_l2_pg_dsn()


def sqlite_stats(con, table, date, volcol):
    cur = con.execute(
        f"SELECT count(*), COALESCE(sum({volcol}),0), "
        f"COALESCE(sum(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END),0), "
        f"COALESCE(sum(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END),0) "
        f"FROM {table} WHERE trade_date=?", (date,))
    return cur.fetchone()


def pg_stats(cur, table, date, volcol):
    cur.execute(
        f"SELECT count(*), COALESCE(sum({volcol}),0), "
        f"COALESCE(sum(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END),0), "
        f"COALESCE(sum(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END),0) "
        f"FROM {table} WHERE trade_date=%s", (date,))
    return cur.fetchone()


def main():
    dates = sys.argv[1:]
    scon = sqlite3.connect(SQLITE, uri=True, timeout=30)
    pcon = psycopg2.connect(PG_DSN)
    pcur = pcon.cursor()

    if not dates:
        # Never run DISTINCT over tens of millions of rows.  Read TimescaleDB
        # chunk metadata (one row per day) and then verify each selected day.
        pcur.execute("SELECT DISTINCT range_start::date::text "
                     "FROM timescaledb_information.chunks "
                     "WHERE hypertable_name IN ('l2_trans','l2_order') "
                     "AND range_start>=now()-interval '14 days' ORDER BY 1")
        dates = [r[0] for r in pcur.fetchall()]
        if not dates:
            print("PG 里还没有任何 L2 数据(双写未启用或未到交易日)。")
            return

    all_ok = True
    for d in dates:
        print(f"\n===== {d} =====")
        for table, volcol in [("l2_trans", "trade_volume"), ("l2_order", "order_volume")]:
            s = sqlite_stats(scon, table, d, volcol)
            p = pg_stats(pcur, table, d, volcol)
            cnt_ok = (s[0] == p[0])
            vol_ok = (int(s[1]) == int(p[1]))
            mark = "OK " if (cnt_ok and vol_ok) else "DIFF"
            if not (cnt_ok and vol_ok):
                all_ok = False
            print(f"  [{mark}] {table:9} SQLite cnt={s[0]:>10,} vol={int(s[1]):>14,} B={s[2]:>9,} S={s[3]:>9,}")
            print(f"        {'':9} PG     cnt={p[0]:>10,} vol={int(p[1]):>14,} B={p[2]:>9,} S={p[3]:>9,}"
                  + (f"   <== 差 cnt={p[0]-s[0]:+,} vol={int(p[1])-int(s[1]):+,}" if not (cnt_ok and vol_ok) else ""))

    scon.close()
    pcon.close()
    print("\n" + ("===== 全部一致 PASS =====" if all_ok else "===== 存在差异，见上 DIFF ====="))
    sys.exit(0 if all_ok else 2)


if __name__ == "__main__":
    main()
