# -*- coding: utf-8 -*-
"""ClickHouse盘后发现服务的本地派生数据与审计存储。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Sequence


DEFAULT_DB = "./data/ch_discovery.db"


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
CREATE TABLE IF NOT EXISTS security_master(
  code TEXT PRIMARY KEY, ts_code TEXT NOT NULL, ch_code TEXT NOT NULL,
  name TEXT NOT NULL, exchange TEXT NOT NULL, market TEXT NOT NULL,
  list_date TEXT NOT NULL, snapshot_date TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS discovery_runs(
  run_id TEXT PRIMARY KEY, trade_date TEXT NOT NULL, target_date TEXT,
  status TEXT NOT NULL, shadow_mode INTEGER NOT NULL DEFAULT 1,
  source_max_time TEXT, universe_count INTEGER DEFAULT 0,
  eligible_count INTEGER DEFAULT 0, ranked_count INTEGER DEFAULT 0,
  duration_seconds REAL, error TEXT, started_at TEXT NOT NULL, completed_at TEXT
);
CREATE TABLE IF NOT EXISTS daily_factors(
  trade_date TEXT NOT NULL, code TEXT NOT NULL, name TEXT,
  retail_buy REAL, retail_sell REAL, medium_buy REAL, medium_sell REAL,
  big_buy REAL, big_sell REAL, institution_buy REAL, institution_sell REAL,
  close REAL, pct_chg REAL, amount REAL, turnover_rate REAL,
  active_buy REAL, active_sell REAL, big_active_buy REAL, big_active_sell REAL,
  source_max_time TEXT, missing_fields TEXT, feature_version TEXT NOT NULL,
  updated_at TEXT NOT NULL, PRIMARY KEY(trade_date,code)
);
CREATE INDEX IF NOT EXISTS idx_daily_factors_code_date ON daily_factors(code,trade_date);
CREATE TABLE IF NOT EXISTS candidate_rank(
  run_id TEXT NOT NULL, trade_date TEXT NOT NULL, target_date TEXT NOT NULL,
  code TEXT NOT NULL, name TEXT, rank INTEGER NOT NULL,
  discovery_score REAL NOT NULL, features_json TEXT NOT NULL,
  reason_json TEXT NOT NULL, eligible INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(run_id,code)
);
CREATE INDEX IF NOT EXISTS idx_candidate_target_rank ON candidate_rank(target_date,rank);
CREATE TABLE IF NOT EXISTS pool_versions(
  pool_version TEXT PRIMARY KEY, run_id TEXT NOT NULL, target_date TEXT NOT NULL,
  source_trade_date TEXT NOT NULL, status TEXT NOT NULL,
  shadow_mode INTEGER NOT NULL, member_count INTEGER NOT NULL,
  created_at TEXT NOT NULL, published_at TEXT
);
CREATE TABLE IF NOT EXISTS pool_members(
  pool_version TEXT NOT NULL, code TEXT NOT NULL, name TEXT,
  rank INTEGER NOT NULL, member_type TEXT NOT NULL,
  protected_reason TEXT, PRIMARY KEY(pool_version,code)
);
CREATE TABLE IF NOT EXISTS pool_change_log(
  pool_version TEXT NOT NULL, code TEXT NOT NULL, action TEXT NOT NULL,
  old_rank INTEGER, new_rank INTEGER, reason TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS discovery_outcomes(
  signal_date TEXT NOT NULL, result_date TEXT NOT NULL, code TEXT NOT NULL,
  selected_rank INTEGER, next_close_return REAL, benchmark_return REAL,
  excess_return REAL, created_at TEXT NOT NULL,
  PRIMARY KEY(signal_date,result_date,code)
);
"""


def connect(path: str = DEFAULT_DB) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


@contextmanager
def transaction(path: str = DEFAULT_DB):
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def save_security_master(stocks, snapshot_date: str, path: str = DEFAULT_DB) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with transaction(path) as db:
        db.executemany("""
          INSERT INTO security_master(code,ts_code,ch_code,name,exchange,market,list_date,snapshot_date,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?)
          ON CONFLICT(code) DO UPDATE SET ts_code=excluded.ts_code,ch_code=excluded.ch_code,
          name=excluded.name,exchange=excluded.exchange,market=excluded.market,list_date=excluded.list_date,
          snapshot_date=excluded.snapshot_date,updated_at=excluded.updated_at
        """, [(s.code,s.ts_code,s.ch_code,s.name,s.exchange,s.market,s.list_date,snapshot_date,now) for s in stocks])


def load_security_master(path: str = DEFAULT_DB):
    with connect(path) as db:
        return [dict(r) for r in db.execute("SELECT * FROM security_master ORDER BY code")]


def upsert_daily_factors(rows: Iterable[Mapping], path: str = DEFAULT_DB) -> int:
    columns = ("trade_date","code","name","retail_buy","retail_sell","medium_buy","medium_sell",
               "big_buy","big_sell","institution_buy","institution_sell","close","pct_chg","amount",
               "turnover_rate","active_buy","active_sell","big_active_buy","big_active_sell",
               "source_max_time","missing_fields","feature_version","updated_at")
    values=[]
    now=datetime.now().isoformat(timespec="seconds")
    for row in rows:
        item=dict(row); item.setdefault("updated_at",now)
        if isinstance(item.get("missing_fields"),(list,tuple,set)):
            item["missing_fields"]=json.dumps(sorted(item["missing_fields"]),ensure_ascii=False)
        values.append(tuple(item.get(c) for c in columns))
    if not values:
        return 0
    ph=",".join("?" for _ in columns)
    updates=",".join(f"{c}=excluded.{c}" for c in columns if c not in ("trade_date","code"))
    with transaction(path) as db:
        db.executemany(f"INSERT INTO daily_factors({','.join(columns)}) VALUES({ph}) ON CONFLICT(trade_date,code) DO UPDATE SET {updates}",values)
    return len(values)


def factor_history(codes: Sequence[str], max_days: int = 20, path: str = DEFAULT_DB):
    if not codes:
        return {}
    out={code:[] for code in codes}
    with connect(path) as db:
        for pos in range(0,len(codes),400):
            batch=list(codes[pos:pos+400]); ph=",".join("?" for _ in batch)
            rows=db.execute(f"SELECT * FROM daily_factors WHERE code IN ({ph}) ORDER BY code,trade_date DESC",batch)
            for row in rows:
                bucket=out.setdefault(row["code"],[])
                if len(bucket)<max_days:
                    bucket.append(dict(row))
    for code in out:
        out[code].reverse()
    return out


def cleanup_retention(path: str = DEFAULT_DB, keep_trading_days: int = 260) -> dict:
    """只清除超期派生明细；池版本和变更审计长期保留。"""
    with transaction(path) as db:
        dates=[r[0] for r in db.execute("SELECT DISTINCT trade_date FROM daily_factors ORDER BY trade_date DESC")]
        expired=dates[max(1,int(keep_trading_days)):]
        removed_factors=removed_candidates=removed_outcomes=0
        if expired:
            ph=",".join("?" for _ in expired)
            removed_factors=db.execute(f"DELETE FROM daily_factors WHERE trade_date IN ({ph})",expired).rowcount
            old_runs=[r[0] for r in db.execute(f"SELECT run_id FROM discovery_runs WHERE trade_date IN ({ph})",expired)]
            if old_runs:
                rph=",".join("?" for _ in old_runs)
                removed_candidates=db.execute(f"DELETE FROM candidate_rank WHERE run_id IN ({rph})",old_runs).rowcount
            removed_outcomes=db.execute(f"DELETE FROM discovery_outcomes WHERE signal_date IN ({ph})",expired).rowcount
        # 失败运行不含有价值结果，30日后清除。
        removed_failed=db.execute("DELETE FROM discovery_runs WHERE status='failed' AND datetime(started_at)<datetime('now','-30 day')").rowcount
    return {"expired_dates":len(expired),"removed_factors":removed_factors,
            "removed_candidates":removed_candidates,"removed_outcomes":removed_outcomes,
            "removed_failed_runs":removed_failed}
