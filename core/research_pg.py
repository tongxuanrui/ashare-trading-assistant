# -*- coding: utf-8 -*-
"""PostgreSQL schema and transactions for non-production-rule research ledgers.

These tables persist observations around locked engine outputs.  They never
rescore, filter, or otherwise change v5.2/v6.2 decisions.
"""
from __future__ import annotations

from contextlib import contextmanager

from core.l2_pg import connection


SCHEMA = """
CREATE TABLE IF NOT EXISTS data_snapshots(
  snapshot_id TEXT PRIMARY KEY,
  created_at TIMESTAMPTZ NOT NULL,
  trade_date DATE NOT NULL,
  pool_version TEXT NOT NULL,
  engine_name TEXT NOT NULL,
  engine_sha256 TEXT NOT NULL,
  quality_passed INTEGER NOT NULL,
  quality_json TEXT NOT NULL,
  result_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS signal_events(
  signal_id TEXT PRIMARY KEY,
  event_key TEXT NOT NULL UNIQUE,
  trade_date DATE NOT NULL,
  signal_at TIMESTAMPTZ NOT NULL,
  code TEXT NOT NULL,
  name TEXT,
  pool_version TEXT NOT NULL,
  engine_name TEXT NOT NULL,
  engine_sha256 TEXT NOT NULL,
  raw_result_json TEXT NOT NULL,
  score DOUBLE PRECISION,
  rank_in_pool INTEGER,
  data_snapshot_id TEXT NOT NULL REFERENCES data_snapshots(snapshot_id),
  data_quality_passed INTEGER NOT NULL,
  signal_reason TEXT,
  event_type TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signal_events_due ON signal_events(trade_date,code);
CREATE INDEX IF NOT EXISTS idx_signal_events_rank ON signal_events(trade_date,rank_in_pool);
CREATE TABLE IF NOT EXISTS signal_outcomes(
  signal_id TEXT PRIMARY KEY REFERENCES signal_events(signal_id),
  result_date DATE,
  next_open DOUBLE PRECISION,
  next_close DOUBLE PRECISION,
  return_open_close_1d DOUBLE PRECISION,
  return_close_close_1d DOUBLE PRECISION,
  return_3d DOUBLE PRECISION,
  return_5d DOUBLE PRECISION,
  mfe_1d DOUBLE PRECISION,
  mae_1d DOUBLE PRECISION,
  mfe_3d DOUBLE PRECISION,
  mae_3d DOUBLE PRECISION,
  benchmark_return DOUBLE PRECISION,
  sector_return DOUBLE PRECISION,
  excess_return DOUBLE PRECISION,
  tradable_at_open INTEGER,
  limit_up_at_open INTEGER,
  limit_down_at_open INTEGER,
  estimated_slippage DOUBLE PRECISION,
  estimated_fees DOUBLE PRECISION,
  net_return DOUBLE PRECISION,
  status TEXT NOT NULL DEFAULT 'pending',
  error TEXT,
  filled_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS executions(
  execution_id TEXT PRIMARY KEY,
  signal_id TEXT REFERENCES signal_events(signal_id),
  code TEXT NOT NULL,
  side TEXT NOT NULL,
  planned_price DOUBLE PRECISION,
  actual_price DOUBLE PRECISION NOT NULL,
  quantity INTEGER NOT NULL,
  fees DOUBLE PRECISION DEFAULT 0,
  slippage_bps DOUBLE PRECISION,
  executed_at TIMESTAMPTZ NOT NULL,
  source TEXT NOT NULL,
  confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS news_events(
  event_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  summary TEXT,
  first_publish_at TEXT,
  last_publish_at TEXT,
  category TEXT,
  sentiment TEXT,
  source_count INTEGER NOT NULL DEFAULT 1,
  confidence_state TEXT NOT NULL DEFAULT 'source_only',
  shadow_only INTEGER NOT NULL DEFAULT 1,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS news_event_sources(
  event_id TEXT NOT NULL REFERENCES news_events(event_id),
  news_record_id BIGINT NOT NULL UNIQUE,
  source TEXT,
  url TEXT,
  publish_at TEXT,
  PRIMARY KEY(event_id,news_record_id)
);
CREATE TABLE IF NOT EXISTS news_event_links(
  event_id TEXT NOT NULL REFERENCES news_events(event_id),
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  link_basis TEXT NOT NULL,
  PRIMARY KEY(event_id,entity_type,entity_id)
);
CREATE TABLE IF NOT EXISTS news_event_outcomes(
  event_id TEXT NOT NULL REFERENCES news_events(event_id),
  entity_id TEXT NOT NULL,
  horizon TEXT NOT NULL,
  return_pct DOUBLE PRECISION,
  excess_return DOUBLE PRECISION,
  result_date DATE,
  filled_at TIMESTAMPTZ,
  PRIMARY KEY(event_id,entity_id,horizon)
);
"""


def ensure_schema() -> None:
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA)


@contextmanager
def transaction():
    with connection() as conn:
        conn.autocommit = False
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.autocommit = True
