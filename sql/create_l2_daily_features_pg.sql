CREATE TABLE IF NOT EXISTS l2_feature_runs (
    run_id text PRIMARY KEY,
    trade_date date NOT NULL,
    source_type text NOT NULL,
    scope text NOT NULL,
    feature_version text NOT NULL,
    status text NOT NULL,
    expected_count integer NOT NULL DEFAULT 0,
    completed_count integer NOT NULL DEFAULT 0,
    complete_ratio double precision NOT NULL DEFAULT 0,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    error text,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_l2_feature_runs_date
    ON l2_feature_runs(trade_date DESC, source_type, status);

CREATE TABLE IF NOT EXISTS sector_stock_membership_daily (
    trade_date date NOT NULL,
    sector_type text NOT NULL,
    sector_code text NOT NULL,
    sector_name text NOT NULL,
    stock_code text NOT NULL,
    stock_name text,
    source_type text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(trade_date, sector_type, sector_code, stock_code)
);
CREATE INDEX IF NOT EXISTS idx_sector_membership_stock
    ON sector_stock_membership_daily(stock_code, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_sector_membership_sector
    ON sector_stock_membership_daily(sector_type, sector_code, trade_date DESC);

CREATE TABLE IF NOT EXISTS stock_l2_daily_features (
    trade_date date NOT NULL,
    code text NOT NULL,
    stock_name text,
    market text NOT NULL,
    source_type text NOT NULL,
    scope text NOT NULL,
    is_official boolean NOT NULL DEFAULT false,
    feature_version text NOT NULL,
    run_id text NOT NULL REFERENCES l2_feature_runs(run_id),
    total_trade_count bigint NOT NULL DEFAULT 0,
    valid_direction_count bigint NOT NULL DEFAULT 0,
    zero_order_no_count bigint NOT NULL DEFAULT 0,
    unresolved_direction_count bigint NOT NULL DEFAULT 0,
    total_turnover double precision NOT NULL DEFAULT 0,
    active_buy_amount double precision NOT NULL DEFAULT 0,
    active_sell_amount double precision NOT NULL DEFAULT 0,
    net_active_amount double precision NOT NULL DEFAULT 0,
    buy_amount_ratio double precision,
    active_buy_count bigint NOT NULL DEFAULT 0,
    active_sell_count bigint NOT NULL DEFAULT 0,
    small_buy_amount double precision NOT NULL DEFAULT 0,
    small_sell_amount double precision NOT NULL DEFAULT 0,
    medium_buy_amount double precision NOT NULL DEFAULT 0,
    medium_sell_amount double precision NOT NULL DEFAULT 0,
    large_buy_amount double precision NOT NULL DEFAULT 0,
    large_sell_amount double precision NOT NULL DEFAULT 0,
    super_buy_amount double precision NOT NULL DEFAULT 0,
    super_sell_amount double precision NOT NULL DEFAULT 0,
    big_net_300k double precision NOT NULL DEFAULT 0,
    super_net_1m double precision NOT NULL DEFAULT 0,
    big_net_ratio double precision,
    super_net_ratio double precision,
    open_30m_net double precision NOT NULL DEFAULT 0,
    morning_net double precision NOT NULL DEFAULT 0,
    afternoon_net double precision NOT NULL DEFAULT 0,
    close_30m_net double precision NOT NULL DEFAULT 0,
    active_buy_vwap double precision,
    active_sell_vwap double precision,
    pct_chg double precision,
    turnover_rate double precision,
    source_first_time timestamptz,
    source_last_time timestamptz,
    coverage_to_close boolean NOT NULL DEFAULT false,
    direction_valid_ratio double precision,
    completeness_status text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY(trade_date, code, source_type, feature_version)
);
CREATE INDEX IF NOT EXISTS idx_stock_l2_features_code_date
    ON stock_l2_daily_features(code, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_stock_l2_features_date_official
    ON stock_l2_daily_features(trade_date DESC, is_official, completeness_status);
CREATE INDEX IF NOT EXISTS idx_stock_l2_features_big_ratio
    ON stock_l2_daily_features(trade_date DESC, big_net_ratio DESC);

CREATE TABLE IF NOT EXISTS sector_l2_daily_features (
    trade_date date NOT NULL,
    sector_type text NOT NULL DEFAULT 'custom',
    sector_code text NOT NULL,
    sector_name text NOT NULL,
    source_type text NOT NULL,
    feature_version text NOT NULL,
    run_id text NOT NULL REFERENCES l2_feature_runs(run_id),
    member_count integer NOT NULL DEFAULT 0,
    data_member_count integer NOT NULL DEFAULT 0,
    complete_member_count integer NOT NULL DEFAULT 0,
    coverage_ratio double precision NOT NULL DEFAULT 0,
    total_turnover double precision NOT NULL DEFAULT 0,
    net_active_amount double precision NOT NULL DEFAULT 0,
    big_net_amount double precision NOT NULL DEFAULT 0,
    super_net_amount double precision NOT NULL DEFAULT 0,
    net_active_ratio double precision,
    big_net_ratio double precision,
    positive_member_count integer NOT NULL DEFAULT 0,
    negative_member_count integer NOT NULL DEFAULT 0,
    positive_member_ratio double precision,
    top1_concentration double precision,
    top3_concentration double precision,
    top5_concentration double precision,
    hhi_concentration double precision,
    leader_code text,
    leader_name text,
    leader_big_net_ratio double precision,
    leader_relative_strength double precision,
    sector_rank integer,
    rank_change_1d integer,
    rank_change_3d integer,
    rank_change_5d integer,
    inflow_days_3d integer,
    inflow_days_5d integer,
    rotation_score double precision,
    rotation_state text,
    completeness_status text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY(trade_date, sector_type, sector_code, source_type, feature_version)
);
CREATE INDEX IF NOT EXISTS idx_sector_l2_features_rank
    ON sector_l2_daily_features(trade_date DESC, sector_type, sector_rank);
CREATE INDEX IF NOT EXISTS idx_sector_l2_features_name_date
    ON sector_l2_daily_features(sector_name, trade_date DESC);

CREATE OR REPLACE VIEW stock_l2_daily_features_current AS
SELECT DISTINCT ON (trade_date, code) *
FROM stock_l2_daily_features
ORDER BY trade_date, code, is_official DESC, calculated_at DESC;

CREATE OR REPLACE VIEW sector_l2_daily_features_current AS
SELECT DISTINCT ON (trade_date, sector_type, sector_code) *
FROM sector_l2_daily_features
ORDER BY trade_date, sector_type, sector_code,
         CASE WHEN source_type='ClickHouse' THEN 1 ELSE 0 END DESC,
         calculated_at DESC;

-- Inferred rotation pairing, not traced cash identity. The view pairs the
-- strongest outflow groups with the strongest inflow groups of the same day.
CREATE OR REPLACE VIEW sector_rotation_transitions_current AS
WITH base AS (
    SELECT * FROM sector_l2_daily_features_current
    WHERE completeness_status='COMPLETE'
),
inflows AS (
    SELECT *,
           row_number() OVER (
             PARTITION BY trade_date,sector_type
             ORDER BY rotation_score DESC,big_net_amount DESC
           ) AS pair_no
    FROM base WHERE big_net_amount>0
),
outflows AS (
    SELECT *,
           row_number() OVER (
             PARTITION BY trade_date,sector_type
             ORDER BY rotation_score ASC,big_net_amount ASC
           ) AS pair_no
    FROM base WHERE big_net_amount<0
)
SELECT i.trade_date,i.sector_type,i.pair_no,
       o.sector_code AS from_sector_code,
       o.sector_name AS from_sector_name,
       i.sector_code AS to_sector_code,
       i.sector_name AS to_sector_name,
       least(abs(o.big_net_amount),i.big_net_amount) AS inferred_amount,
       least(
         1.0,
         (
           COALESCE(i.positive_member_ratio,0)
           + (1-COALESCE(o.positive_member_ratio,1))
         ) / 2
         * least(1.0,sqrt(least(i.data_member_count,o.data_member_count)/20.0))
       ) AS confidence,
       i.inflow_days_5d AS target_inflow_days_5d,
       o.inflow_days_5d AS source_inflow_days_5d,
       'inferred_from_same_day_sector_outflow_and_inflow;not_cash_tracing'
         AS inference_note
FROM inflows i
JOIN outflows o USING(trade_date,sector_type,pair_no)
WHERE i.pair_no<=10;

-- Fixed-pool query layer: applications read compact PG rows and never rescan
-- raw CH ticks for routine five-day analysis.
CREATE OR REPLACE VIEW locked_pool_l2_daily_features_current AS
SELECT f.*,l.priority AS locked_priority,l.reason AS locked_reason
FROM stock_l2_daily_features_current f
JOIN pool_locked_codes l ON l.code=f.code AND l.enabled
WHERE f.source_type='ClickHouse';

CREATE OR REPLACE VIEW locked_pool_l2_latest_5d AS
WITH ranked AS (
    SELECT f.*,
           row_number() OVER (
             PARTITION BY f.code ORDER BY f.trade_date DESC
           ) AS day_rank
    FROM locked_pool_l2_daily_features_current f
    WHERE f.completeness_status='COMPLETE'
)
SELECT * FROM ranked WHERE day_rank<=5;

CREATE OR REPLACE VIEW locked_pool_l2_5d_coverage AS
WITH latest_dates AS (
    SELECT DISTINCT trade_date
    FROM stock_l2_daily_features_current
    WHERE source_type='ClickHouse'
    ORDER BY trade_date DESC
    LIMIT 5
)
SELECT l.code,l.name,
       count(f.trade_date) FILTER (
         WHERE f.completeness_status='COMPLETE'
       )::integer AS complete_days,
       min(f.trade_date) AS first_date,
       max(f.trade_date) AS last_date,
       CASE WHEN count(f.trade_date) FILTER (
         WHERE f.completeness_status='COMPLETE'
       )=5 THEN 'COMPLETE' ELSE 'INCOMPLETE' END AS coverage_status
FROM pool_locked_codes l
CROSS JOIN latest_dates d
LEFT JOIN stock_l2_daily_features_current f
  ON f.code=l.code AND f.trade_date=d.trade_date
 AND f.source_type='ClickHouse'
WHERE l.enabled
GROUP BY l.code,l.name;

-- Sector rows retain full-market breadth; the view only filters to sectors
-- that contain at least one enabled locked stock.
CREATE OR REPLACE VIEW locked_pool_sector_l2_latest_5d AS
WITH latest_dates AS (
    SELECT DISTINCT trade_date
    FROM sector_l2_daily_features_current
    WHERE source_type='ClickHouse'
    ORDER BY trade_date DESC
    LIMIT 5
),
memberships AS (
    SELECT m.trade_date,m.sector_type,m.sector_code,m.stock_code
    FROM sector_stock_membership_daily m
    JOIN latest_dates d USING(trade_date)
    UNION ALL
    SELECT d.trade_date,'custom',
           lower(replace(COALESCE(NULLIF(s.sector_code,''),s.sector_name),' ','_')),
           s.stock_code
    FROM sector_stock_map s
    CROSS JOIN latest_dates d
    WHERE s.is_active AND s.mapping_date<=d.trade_date
),
relevant AS (
    SELECT DISTINCT m.trade_date,m.sector_type,m.sector_code
    FROM memberships m
    JOIN pool_locked_codes l ON l.code=m.stock_code AND l.enabled
)
SELECT f.*
FROM sector_l2_daily_features_current f
JOIN relevant r USING(trade_date,sector_type,sector_code)
WHERE f.source_type='ClickHouse';
