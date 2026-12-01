-- Production query indexes for B/S-only L2 analysis.
-- Run each statement outside a transaction so CONCURRENTLY does not block
-- the MQTT writer.

CREATE INDEX IF NOT EXISTS idx_l2_trans_date_code_time_bs
ON l2_trans(trade_date, code, trade_time)
WITH (timescaledb.transaction_per_chunk)
WHERE bs_flag IN ('B','S');

CREATE INDEX IF NOT EXISTS idx_l2_trans_code_date_created_bs
ON l2_trans(code, trade_date, created_at DESC)
WITH (timescaledb.transaction_per_chunk)
WHERE bs_flag IN ('B','S');

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_analysis_trail_v52_code_date
ON analysis_trail(
  (split_part(stock_code,'.',1)),
  ((v5_raw_json->>'l2_date')) DESC
)
WHERE pipeline_version='v5.2_daily_snapshot';
