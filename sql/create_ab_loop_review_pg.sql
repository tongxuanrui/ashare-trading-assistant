CREATE TABLE IF NOT EXISTS ab_loop_review_snapshots (
    snapshot_id text PRIMARY KEY,
    period_type text NOT NULL CHECK (period_type IN ('daily','week_to_date')),
    period_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    evidence jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS ab_loop_review_period ON ab_loop_review_snapshots(period_type,period_key);
CREATE TABLE IF NOT EXISTS ab_loop_human_reviews (
    review_id text PRIMARY KEY,
    snapshot_id text NOT NULL REFERENCES ab_loop_review_snapshots(snapshot_id),
    reviewer text NOT NULL CHECK (length(trim(reviewer)) > 0),
    decision text NOT NULL CHECK (decision IN ('ACKNOWLEDGED','NEEDS_DATA','REVIEWED','REJECTED')),
    note text NOT NULL CHECK (length(trim(note)) > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Review records are append-only evidence, not a strategy permission or command.
CREATE OR REPLACE FUNCTION ab_loop_review_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'AB review evidence is append-only'; END $$;
DROP TRIGGER IF EXISTS ab_loop_review_snapshot_immutable ON ab_loop_review_snapshots;
CREATE TRIGGER ab_loop_review_snapshot_immutable BEFORE UPDATE OR DELETE ON ab_loop_review_snapshots
FOR EACH ROW EXECUTE FUNCTION ab_loop_review_immutable();
DROP TRIGGER IF EXISTS ab_loop_human_review_immutable ON ab_loop_human_reviews;
CREATE TRIGGER ab_loop_human_review_immutable BEFORE UPDATE OR DELETE ON ab_loop_human_reviews
FOR EACH ROW EXECUTE FUNCTION ab_loop_review_immutable();
