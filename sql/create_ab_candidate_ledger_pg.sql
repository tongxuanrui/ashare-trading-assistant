CREATE TABLE IF NOT EXISTS ab_candidate_runs (
    signal_date date PRIMARY KEY,
    status text NOT NULL CHECK (status IN ('COMPLETE','FAILED')),
    universe text NOT NULL,
    universe_count integer NOT NULL,
    candidate_count integer NOT NULL,
    completed_at timestamptz NOT NULL DEFAULT now(),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS ab_daily_candidates (
    signal_date date NOT NULL REFERENCES ab_candidate_runs(signal_date)
        ON DELETE CASCADE,
    code text NOT NULL,
    name text NOT NULL DEFAULT '',
    score double precision NOT NULL,
    ranking_score double precision NOT NULL,
    evidence jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (signal_date, code)
);

CREATE INDEX IF NOT EXISTS idx_ab_daily_candidates_code_date
    ON ab_daily_candidates(code, signal_date DESC);
