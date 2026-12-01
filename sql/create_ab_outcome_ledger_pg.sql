-- Observation ledger only. Never submits orders or changes AB candidate rules.
CREATE TABLE IF NOT EXISTS ab_outcome_loop_state (
    singleton smallint PRIMARY KEY CHECK (singleton = 1),
    activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ledger_version text NOT NULL,
    benchmark_code text NOT NULL DEFAULT '000300.SH'
);
INSERT INTO ab_outcome_loop_state(singleton,ledger_version)
VALUES (1,'ab_candidate_observation_v1') ON CONFLICT(singleton) DO NOTHING;

CREATE TABLE IF NOT EXISTS ab_outcome_batches (
    batch_id text PRIMARY KEY,
    signal_date date NOT NULL,
    cohort text NOT NULL CHECK (cohort IN ('PROSPECTIVE','HISTORICAL_RECOVERY')),
    capture_mode text NOT NULL CHECK (capture_mode IN ('LIVE_PUBLICATION','HISTORICAL_RECOVERY')),
    published_at timestamptz NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    strategy_version text NOT NULL,
    strategy_manifest jsonb NOT NULL,
    payload_sha256 text NOT NULL,
    universe_count integer NOT NULL CHECK (universe_count >= 0),
    candidate_count integer NOT NULL CHECK (candidate_count >= 0),
    publication_detail jsonb NOT NULL,
    candidate_payload jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ab_outcome_batches_day ON ab_outcome_batches(signal_date);

CREATE TABLE IF NOT EXISTS ab_outcome_candidates (
    observation_id text PRIMARY KEY,
    batch_id text NOT NULL REFERENCES ab_outcome_batches(batch_id),
    code text NOT NULL,
    name text NOT NULL,
    candidate_rank integer NOT NULL CHECK (candidate_rank > 0),
    evidence jsonb NOT NULL,
    UNIQUE (batch_id,code)
);

CREATE TABLE IF NOT EXISTS ab_candidate_outcomes (
    observation_id text NOT NULL REFERENCES ab_outcome_candidates(observation_id),
    horizon integer NOT NULL CHECK (horizon IN (1,3,5,7)),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','BLOCKED','COMPLETE')),
    reason text NOT NULL DEFAULT 'AWAITING_OBSERVATION_WINDOW',
    first_entry_date date,
    target_date date,
    benchmark_code text NOT NULL,
    publication_timing text,
    forward_sample_eligible boolean NOT NULL DEFAULT false,
    metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
    provenance jsonb NOT NULL DEFAULT '{}'::jsonb,
    checked_at timestamptz,
    completed_at timestamptz,
    PRIMARY KEY (observation_id,horizon)
);
CREATE INDEX IF NOT EXISTS idx_ab_candidate_outcomes_due ON ab_candidate_outcomes(status,horizon);

-- Immutable capture evidence is not replaced when a day is rerun or revised.
CREATE OR REPLACE FUNCTION ab_outcome_deny_capture_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION 'AB outcome capture evidence is immutable: %', TG_TABLE_NAME;
END $$;
DROP TRIGGER IF EXISTS ab_outcome_batches_immutable ON ab_outcome_batches;
CREATE TRIGGER ab_outcome_batches_immutable BEFORE UPDATE OR DELETE ON ab_outcome_batches
FOR EACH ROW EXECUTE FUNCTION ab_outcome_deny_capture_mutation();
DROP TRIGGER IF EXISTS ab_outcome_candidates_immutable ON ab_outcome_candidates;
CREATE TRIGGER ab_outcome_candidates_immutable BEFORE UPDATE OR DELETE ON ab_outcome_candidates
FOR EACH ROW EXECUTE FUNCTION ab_outcome_deny_capture_mutation();
