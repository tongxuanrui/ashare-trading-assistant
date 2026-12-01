-- 珍宝岛 AB 前瞻执行闭环（SHADOW）。
-- 只记录计划与券商回执，不提交订单，不改变生产评分或持仓。

CREATE TABLE IF NOT EXISTS ab_execution_loop_state (
    singleton SMALLINT PRIMARY KEY CHECK (singleton = 1),
    activated_at TIMESTAMPTZ NOT NULL,
    target_samples INTEGER NOT NULL DEFAULT 30 CHECK (target_samples > 0)
);
INSERT INTO ab_execution_loop_state(singleton, activated_at, target_samples)
VALUES(1, now(), 30) ON CONFLICT(singleton) DO NOTHING;

CREATE TABLE IF NOT EXISTS ab_execution_plans (
    plan_key TEXT PRIMARY KEY,
    notification_id TEXT NOT NULL UNIQUE,
    cohort TEXT NOT NULL DEFAULT 'PROSPECTIVE'
        CHECK (cohort IN ('PROSPECTIVE','HISTORICAL_RECOVERY')),
    signal_date DATE,
    plan_date DATE NOT NULL,
    code TEXT NOT NULL,
    sent_at TIMESTAMPTZ NOT NULL,
    entry_low NUMERIC(18,6) NOT NULL,
    entry_high NUMERIC(18,6) NOT NULL,
    hard_stop NUMERIC(18,6),
    first_target NUMERIC(18,6),
    score NUMERIC(10,4),
    candidate_rank INTEGER,
    metadata JSONB NOT NULL,
    source_file TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (entry_low > 0 AND entry_high >= entry_low)
);
ALTER TABLE ab_execution_plans ADD COLUMN IF NOT EXISTS cohort TEXT;
UPDATE ab_execution_plans p SET cohort = CASE
    WHEN p.sent_at >= (SELECT activated_at FROM ab_execution_loop_state WHERE singleton=1)
    THEN 'PROSPECTIVE' ELSE 'HISTORICAL_RECOVERY' END
WHERE cohort IS NULL OR cohort NOT IN ('PROSPECTIVE','HISTORICAL_RECOVERY');
ALTER TABLE ab_execution_plans ALTER COLUMN cohort SET NOT NULL;
ALTER TABLE ab_execution_plans ALTER COLUMN cohort SET DEFAULT 'PROSPECTIVE';
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ab_execution_plans_cohort_check'
          AND conrelid = 'ab_execution_plans'::regclass
    ) THEN
        ALTER TABLE ab_execution_plans ADD CONSTRAINT ab_execution_plans_cohort_check
            CHECK (cohort IN ('PROSPECTIVE','HISTORICAL_RECOVERY'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_ab_execution_plans_code_date
    ON ab_execution_plans(code, plan_date, sent_at);

CREATE TABLE IF NOT EXISTS ab_broker_receipt_files (
    file_sha256 TEXT PRIMARY KEY,
    source_file TEXT NOT NULL,
    broker TEXT NOT NULL,
    account_alias TEXT NOT NULL,
    evidence_type TEXT NOT NULL DEFAULT 'BROKER_EXPORT_FILE',
    row_count INTEGER NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    import_status TEXT NOT NULL,
    error_text TEXT
);

CREATE TABLE IF NOT EXISTS ab_broker_orders (
    receipt_key TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL REFERENCES ab_broker_receipt_files(file_sha256),
    broker TEXT NOT NULL,
    account_alias TEXT NOT NULL,
    broker_order_id TEXT NOT NULL,
    trade_date DATE NOT NULL,
    order_at TIMESTAMPTZ NOT NULL,
    code TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    order_price NUMERIC(18,6),
    order_qty INTEGER NOT NULL CHECK (order_qty > 0),
    filled_qty INTEGER NOT NULL DEFAULT 0 CHECK (filled_qty >= 0),
    order_status TEXT NOT NULL,
    plan_key TEXT REFERENCES ab_execution_plans(plan_key),
    match_status TEXT NOT NULL DEFAULT 'UNMATCHED',
    match_rule TEXT,
    raw_row JSONB NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(broker, account_alias, trade_date, broker_order_id)
);
ALTER TABLE ab_broker_orders ADD COLUMN IF NOT EXISTS plan_key TEXT REFERENCES ab_execution_plans(plan_key);
ALTER TABLE ab_broker_orders ADD COLUMN IF NOT EXISTS match_status TEXT NOT NULL DEFAULT 'UNMATCHED';
ALTER TABLE ab_broker_orders ADD COLUMN IF NOT EXISTS match_rule TEXT;
CREATE INDEX IF NOT EXISTS idx_ab_broker_orders_unmatched
    ON ab_broker_orders(match_status, side, code, order_at);

CREATE TABLE IF NOT EXISTS ab_broker_fills (
    receipt_key TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL REFERENCES ab_broker_receipt_files(file_sha256),
    broker TEXT NOT NULL,
    account_alias TEXT NOT NULL,
    broker_trade_id TEXT NOT NULL,
    broker_order_id TEXT,
    trade_date DATE NOT NULL,
    filled_at TIMESTAMPTZ NOT NULL,
    code TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    fill_price NUMERIC(18,6) NOT NULL CHECK (fill_price > 0),
    fill_qty INTEGER NOT NULL CHECK (fill_qty > 0),
    fill_amount NUMERIC(20,6) NOT NULL CHECK (fill_amount > 0),
    commission NUMERIC(18,6) NOT NULL DEFAULT 0,
    tax NUMERIC(18,6) NOT NULL DEFAULT 0,
    transfer_fee NUMERIC(18,6) NOT NULL DEFAULT 0,
    other_fee NUMERIC(18,6) NOT NULL DEFAULT 0,
    plan_key TEXT REFERENCES ab_execution_plans(plan_key),
    match_status TEXT NOT NULL DEFAULT 'UNMATCHED',
    match_rule TEXT,
    raw_row JSONB NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(broker, account_alias, trade_date, broker_trade_id)
);
CREATE INDEX IF NOT EXISTS idx_ab_broker_fills_unmatched
    ON ab_broker_fills(match_status, side, code, filled_at);

CREATE TABLE IF NOT EXISTS ab_forward_samples (
    plan_key TEXT PRIMARY KEY REFERENCES ab_execution_plans(plan_key),
    sample_status TEXT NOT NULL DEFAULT 'WAITING_FOR_RECEIPT',
    entry_filled_qty INTEGER NOT NULL DEFAULT 0,
    entry_avg_price NUMERIC(18,6),
    entry_first_fill_at TIMESTAMPTZ,
    entry_last_fill_at TIMESTAMPTZ,
    exit_filled_qty INTEGER NOT NULL DEFAULT 0,
    exit_avg_price NUMERIC(18,6),
    exit_first_fill_at TIMESTAMPTZ,
    exit_last_fill_at TIMESTAMPTZ,
    fees_total NUMERIC(18,6) NOT NULL DEFAULT 0,
    realized_net_pnl NUMERIC(20,6),
    realized_net_return_pct NUMERIC(14,8),
    receipt_evidence BOOLEAN NOT NULL DEFAULT false,
    ambiguity_note TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ab_forward_samples_status
    ON ab_forward_samples(sample_status, updated_at);

COMMENT ON TABLE ab_forward_samples IS
    'Every sent AB execution plan is retained. Only PROSPECTIVE plans count toward the 30-sample gate; missing/no-fill outcomes remain in the denominator.';

-- v2: missing costs are unknown, never zero-cost evidence. Old rows stay unverified.
ALTER TABLE ab_broker_fills ADD COLUMN IF NOT EXISTS fee_complete BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE ab_broker_fills ADD COLUMN IF NOT EXISTS missing_fee_fields JSONB NOT NULL DEFAULT '["commission","tax","transfer_fee","other_fee"]';
ALTER TABLE ab_broker_fills ADD COLUMN IF NOT EXISTS review_reason TEXT;
ALTER TABLE ab_broker_orders ADD COLUMN IF NOT EXISTS status_updated_at TIMESTAMPTZ;
ALTER TABLE ab_broker_orders ADD COLUMN IF NOT EXISTS review_reason TEXT;
ALTER TABLE ab_forward_samples ADD COLUMN IF NOT EXISTS fee_complete BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE ab_forward_samples ADD COLUMN IF NOT EXISTS realized_gross_pnl NUMERIC(20,6);
ALTER TABLE ab_forward_samples ALTER COLUMN fees_total DROP NOT NULL;
ALTER TABLE ab_forward_samples ALTER COLUMN fees_total DROP DEFAULT;
CREATE TABLE IF NOT EXISTS ab_broker_receipt_events (
    event_id BIGSERIAL PRIMARY KEY,
    receipt_key TEXT NOT NULL,
    file_sha256 TEXT NOT NULL REFERENCES ab_broker_receipt_files(file_sha256),
    event_kind TEXT NOT NULL,
    old_row JSONB,
    new_row JSONB NOT NULL,
    reason TEXT,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_ab_receipt_events_key ON ab_broker_receipt_events(receipt_key,event_id);
-- Previous service could label absent fees as zero. Reconcile must revalidate.
UPDATE ab_forward_samples SET sample_status='AWAITING_FEE_RECONCILIATION',
    realized_net_pnl=NULL,realized_net_return_pct=NULL,fees_total=NULL
WHERE sample_status='CLOSED_VERIFIED' AND NOT fee_complete;
