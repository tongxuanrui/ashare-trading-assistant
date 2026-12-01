-- Read models for the market -> sector -> stock decision hierarchy.
-- The locked v5.2/v6.2 engines are not changed by this schema.
BEGIN;

CREATE TABLE IF NOT EXISTS v52_history_coverage (
    code text PRIMARY KEY,
    stock_name text NOT NULL DEFAULT '',
    pool_scope text NOT NULL DEFAULT 'locked',
    required_days integer NOT NULL DEFAULT 20,
    complete_days integer NOT NULL DEFAULT 0,
    first_score_date date,
    last_score_date date,
    missing_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
    recent_required_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
    recent_missing_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
    unscorable_dates jsonb NOT NULL DEFAULT '[]'::jsonb,
    ab_eligible boolean NOT NULL DEFAULT false,
    eligibility_status text NOT NULL DEFAULT 'PENDING',
    last_attempt_at timestamptz,
    last_error text,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_v52_history_coverage_status
    ON v52_history_coverage(eligibility_status, complete_days, code);

CREATE TABLE IF NOT EXISTS market_index_daily (
    trade_date date NOT NULL,
    ts_code text NOT NULL,
    close double precision NOT NULL,
    pre_close double precision,
    pct_chg double precision,
    volume double precision,
    amount double precision,
    source_type text NOT NULL DEFAULT 'Tushare',
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(trade_date,ts_code)
);
CREATE INDEX IF NOT EXISTS idx_market_index_daily_code_date
    ON market_index_daily(ts_code,trade_date DESC);

CREATE TABLE IF NOT EXISTS market_source_crosscheck (
    trade_date date PRIMARY KEY,
    status text NOT NULL,
    tushare_trade_date date,
    ch_trans_trade_date date,
    ch_tick_trade_date date,
    pg_feature_trade_date date,
    compared_count integer NOT NULL DEFAULT 0,
    amount_match_ratio double precision,
    median_amount_deviation double precision,
    max_amount_deviation double precision,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    checked_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS market_breadth_daily (
    trade_date date PRIMARY KEY,
    stock_count integer NOT NULL,
    advance_count integer NOT NULL,
    decline_count integer NOT NULL,
    flat_count integer NOT NULL,
    advance_ratio double precision NOT NULL,
    median_pct_chg double precision,
    limit_up_count integer NOT NULL DEFAULT 0,
    limit_down_count integer NOT NULL DEFAULT 0,
    total_amount double precision,
    source_type text NOT NULL DEFAULT 'Tushare',
    completeness_status text NOT NULL DEFAULT 'COMPLETE',
    calculated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS market_regime_daily (
    trade_date date PRIMARY KEY,
    regime text NOT NULL,
    confidence double precision NOT NULL DEFAULT 0,
    regime_score double precision NOT NULL DEFAULT 0,
    advance_ratio double precision,
    median_pct_chg double precision,
    positive_flow_ratio double precision,
    net_active_ratio double precision,
    big_net_ratio double precision,
    leadership_state text NOT NULL DEFAULT 'unknown',
    dominant_sector_code text,
    dominant_sector_name text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    algorithm_version text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sector_regime_daily (
    trade_date date NOT NULL,
    sector_type text NOT NULL,
    sector_code text NOT NULL,
    sector_name text NOT NULL,
    regime text NOT NULL,
    confidence double precision NOT NULL DEFAULT 0,
    priority_score double precision NOT NULL DEFAULT 0,
    sector_rank integer,
    positive_member_ratio double precision,
    big_net_ratio double precision,
    inflow_days_3d integer,
    inflow_days_5d integer,
    leader_code text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    algorithm_version text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(trade_date, sector_type, sector_code, algorithm_version)
);
CREATE INDEX IF NOT EXISTS idx_sector_regime_daily_rank
    ON sector_regime_daily(trade_date DESC, priority_score DESC);

CREATE TABLE IF NOT EXISTS stock_strategy_state_daily (
    trade_date date NOT NULL,
    code text NOT NULL,
    stock_name text NOT NULL DEFAULT '',
    lane text NOT NULL,
    observation_status text NOT NULL DEFAULT 'SHADOW',
    v52_score integer,
    v52_days integer NOT NULL DEFAULT 0,
    v52_slope double precision,
    pma20 double precision,
    flow_days_positive integer NOT NULL DEFAULT 0,
    big_flow_days_positive integer NOT NULL DEFAULT 0,
    sector_code text,
    sector_regime text,
    market_regime text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    algorithm_version text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(trade_date, code, algorithm_version)
);
CREATE INDEX IF NOT EXISTS idx_stock_strategy_state_lane
    ON stock_strategy_state_daily(trade_date DESC, lane, code);

COMMIT;
