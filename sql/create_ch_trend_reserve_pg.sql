BEGIN;

CREATE TABLE IF NOT EXISTS ch_trend_reserve_runs (
    run_id text PRIMARY KEY,
    trade_date date NOT NULL,
    status text NOT NULL,
    algorithm_version text NOT NULL,
    full_market_expected integer NOT NULL,
    full_market_complete integer NOT NULL,
    full_market_ratio double precision NOT NULL,
    eligible_count integer NOT NULL DEFAULT 0,
    reserve_count integer NOT NULL DEFAULT 0,
    backtest jsonb NOT NULL DEFAULT '{}'::jsonb,
    watchlist_snapshot_id text,
    error text,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);
CREATE INDEX IF NOT EXISTS idx_ch_trend_reserve_runs_date
    ON ch_trend_reserve_runs(trade_date DESC, started_at DESC);

CREATE TABLE IF NOT EXISTS ch_trend_reserve_candidates (
    trade_date date NOT NULL,
    code text NOT NULL,
    stock_name text NOT NULL DEFAULT '',
    rank integer NOT NULL,
    evidence_score double precision NOT NULL,
    sector_code text,
    sector_name text,
    sector_regime text,
    net_ratio_1d double precision NOT NULL,
    net_ratio_3d double precision NOT NULL,
    net_ratio_5d double precision NOT NULL,
    big_ratio_1d double precision NOT NULL,
    big_ratio_3d double precision NOT NULL,
    big_ratio_5d double precision,
    positive_flow_days_5d integer NOT NULL,
    pct_chg_1d double precision NOT NULL,
    pct_chg_3d double precision NOT NULL,
    pct_chg_5d double precision,
    total_turnover double precision NOT NULL,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    algorithm_version text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(trade_date, code, algorithm_version)
);
CREATE INDEX IF NOT EXISTS idx_ch_trend_reserve_candidates_rank
    ON ch_trend_reserve_candidates(trade_date DESC, rank);

ALTER TABLE ch_trend_reserve_candidates
    ADD COLUMN IF NOT EXISTS big_ratio_5d double precision,
    ADD COLUMN IF NOT EXISTS pct_chg_5d double precision;

COMMIT;
