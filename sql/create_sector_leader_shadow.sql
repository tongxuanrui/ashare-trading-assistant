-- Research-only PG persistence for the sector leader/midline shadow observer.
-- This schema is also created idempotently by the service at runtime.
CREATE TABLE IF NOT EXISTS sector_leader_shadow_signals (
    signal_date date NOT NULL,
    sector_code text NOT NULL,
    sector_name text NOT NULL,
    signal_type text NOT NULL,
    observation_mode text NOT NULL DEFAULT 'live',
    leader_codes jsonb NOT NULL DEFAULT '[]'::jsonb,
    leader_names jsonb NOT NULL DEFAULT '[]'::jsonb,
    midline_codes jsonb NOT NULL DEFAULT '[]'::jsonb,
    midline_names jsonb NOT NULL DEFAULT '[]'::jsonb,
    candidate_details jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    evidence_complete boolean NOT NULL DEFAULT false,
    active boolean NOT NULL DEFAULT true,
    research_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (signal_date, sector_code, signal_type, research_version)
);

CREATE TABLE IF NOT EXISTS sector_leader_shadow_outcomes (
    signal_date date NOT NULL,
    sector_code text NOT NULL,
    signal_type text NOT NULL,
    horizon integer NOT NULL CHECK (horizon IN (3,5,7)),
    target_date date NOT NULL,
    sector_return double precision,
    sector_relative_return double precision,
    midline_return double precision,
    leader_return double precision,
    positive boolean,
    outperformed boolean,
    observation_mode text NOT NULL DEFAULT 'live',
    research_version text NOT NULL,
    calculated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (signal_date,sector_code,signal_type,horizon,research_version)
);
