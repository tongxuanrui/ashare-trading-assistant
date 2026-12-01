-- PostgreSQL/TimescaleDB MQTT runtime control plane.
-- Run against the local openclaw_l2 database.

BEGIN;

CREATE TABLE IF NOT EXISTS mqtt_runtime_config (
    key text PRIMARY KEY,
    value text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS mqtt_subscription_pool (
    position smallint PRIMARY KEY CHECK (position BETWEEN 1 AND 100),
    code text UNIQUE NOT NULL CHECK (code ~ '^[0-9]{6}$'),
    revision text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mqtt_subscription_pool_revision
    ON mqtt_subscription_pool(revision);

CREATE TABLE IF NOT EXISTS mqtt_subscription_pool_history (
    id bigserial PRIMARY KEY,
    snapshot_id bigint NOT NULL,
    revision text NOT NULL,
    position smallint NOT NULL CHECK (position BETWEEN 1 AND 100),
    code text NOT NULL CHECK (code ~ '^[0-9]{6}$'),
    captured_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(snapshot_id, position)
);

CREATE SEQUENCE IF NOT EXISTS mqtt_subscription_snapshot_id_seq;

CREATE INDEX IF NOT EXISTS idx_mqtt_subscription_history_captured
    ON mqtt_subscription_pool_history(captured_at DESC, snapshot_id DESC);

COMMIT;
