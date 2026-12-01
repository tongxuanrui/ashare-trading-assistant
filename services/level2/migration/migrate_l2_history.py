# -*- coding: utf-8 -*-
"""
历史迁移: SQLite(openclaw.db) 的 l2_trans/l2_order 逐日搬进 TimescaleDB(openclaw_l2, 数据落D盘)。
- 只读 SQLite(mode=ro), 不影响线上。
- 逐日处理(oldest->newest), 每天迁完即压缩该日 chunk -> 磁盘峰值受控。
- 幂等: 某日 PG 行数已等于 SQLite 则跳过; 不等则清掉该日PG行重灌(干净)。

用法:
  python migrate_l2_history.py            # 迁 SQLite 里的全部日期
  python migrate_l2_history.py 2026-06-01 # 只迁 >= 该日
  python migrate_l2_history.py --no-compress
"""
import sqlite3
import sys
import time
import psycopg2
from psycopg2.extras import execute_values
from core.local_secrets import get_l2_pg_dsn

SQLITE = "file:./data/openclaw.db?mode=ro"
PG_DSN = get_l2_pg_dsn()
FETCH = 50000

TABLES = {
    "l2_trans": {
        "cols": ["code", "trade_date", "trade_time", "trade_price", "trade_volume",
                 "trade_amount", "bs_flag", "exec_type", "buy_no", "sell_no", "sub_seq"],
        "int_idx": [8, 9, 10],   # buy_no, sell_no, sub_seq -> coerce int
        "compress_orderby": "trade_time",
    },
    "l2_order": {
        "cols": ["code", "trade_date", "order_time", "order_price", "order_volume",
                 "order_type", "bs_flag", "channel", "seq_no"],
        "int_idx": [7, 8],       # channel, seq_no -> coerce int
        "compress_orderby": "order_time",
    },
}


def _to_int(v):
    try:
        if v is None or v == "":
            return None
        return int(v)
    except (ValueError, TypeError):
        return None


def enable_compression(pcur):
    for t, meta in TABLES.items():
        try:
            pcur.execute(
                f"ALTER TABLE {t} SET (timescaledb.compress, "
                f"timescaledb.compress_segmentby='code', "
                f"timescaledb.compress_orderby='{meta['compress_orderby']}')")
        except Exception as e:
            print(f"  (compress 设置 {t}: {e})")


def compress_day(pcur, table, d):
    try:
        pcur.execute(
            f"SELECT compress_chunk(c, if_not_compressed => true) "
            f"FROM show_chunks(%s, newer_than => %s::date, older_than => (%s::date + 1)) c",
            (table, d, d))
    except Exception as e:
        print(f"    (压缩 {table} {d}: {e})")


def migrate_day(scon, pcon, pcur, table, d):
    meta = TABLES[table]
    cols = meta["cols"]
    s_cnt = scon.execute(f"SELECT count(*) FROM {table} WHERE trade_date=?", (d,)).fetchone()[0]
    pcur.execute(f"SELECT count(*) FROM {table} WHERE trade_date=%s", (d,))
    p_cnt = pcur.fetchone()[0]
    if s_cnt == 0:
        return ("skip-empty", 0)
    if p_cnt == s_cnt:
        return ("skip-done", s_cnt)
    if p_cnt > 0:
        pcur.execute(f"DELETE FROM {table} WHERE trade_date=%s", (d,))
        pcon.commit()

    sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES %s"
    cur = scon.execute(f"SELECT {','.join(cols)} FROM {table} WHERE trade_date=?", (d,))
    moved = 0
    while True:
        rows = cur.fetchmany(FETCH)
        if not rows:
            break
        clean = []
        for r in rows:
            r = list(r)
            for i in meta["int_idx"]:
                r[i] = _to_int(r[i])
            clean.append(tuple(r))
        execute_values(pcur, sql, clean, page_size=5000)
        pcon.commit()
        moved += len(clean)
    return ("migrated", moved)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    no_compress = "--no-compress" in sys.argv
    since = args[0] if args else None

    scon = sqlite3.connect(SQLITE, uri=True, timeout=60)
    pcon = psycopg2.connect(PG_DSN)
    pcur = pcon.cursor()
    if not no_compress:
        enable_compression(pcur)
        pcon.commit()

    # 收集 SQLite 里所有日期(两表并集)
    dates = set()
    for t in TABLES:
        q = f"SELECT DISTINCT trade_date FROM {t}"
        if since:
            q += f" WHERE trade_date >= '{since}'"
        for (d,) in scon.execute(q):
            if d:
                dates.add(str(d))
    dates = sorted(dates)
    print(f"待处理日期 {len(dates)} 天: {dates[0] if dates else '-'} .. {dates[-1] if dates else '-'}")

    for d in dates:
        t0 = time.time()
        line = [d]
        for table in TABLES:
            status, n = migrate_day(scon, pcon, pcur, table, d)
            line.append(f"{table.split('_')[1]}={status}({n:,})")
            if status == "migrated" and not no_compress:
                compress_day(pcur, table, d)
                pcon.commit()
        print(f"  {' '.join(line)}  [{time.time()-t0:.0f}s]")

    scon.close()
    pcon.close()
    print("=== 迁移完成。请跑 compare_l2_sqlite_pg.py 验证一致 ===")


if __name__ == "__main__":
    main()
