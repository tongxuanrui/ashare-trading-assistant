-- Broker holdings are evidence snapshots. Production holdings remain read-only.
CREATE TABLE IF NOT EXISTS ab_account_snapshots (
    snapshot_key TEXT PRIMARY KEY,
    broker TEXT NOT NULL,
    account_alias TEXT NOT NULL,
    owner TEXT NOT NULL,
    snapshot_at TIMESTAMPTZ NOT NULL,
    complete_export BOOLEAN NOT NULL DEFAULT false,
    source_file TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    positions JSONB NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(broker,account_alias,snapshot_at,source_sha256)
);
CREATE INDEX IF NOT EXISTS idx_ab_account_snapshots_latest
    ON ab_account_snapshots(broker,account_alias,snapshot_at DESC);
