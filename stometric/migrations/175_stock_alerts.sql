ALTER TABLE notify_settings ADD COLUMN IF NOT EXISTS notes jsonb NOT NULL DEFAULT '{}';
ALTER TABLE notify_settings ADD COLUMN IF NOT EXISTS stock_days int NOT NULL DEFAULT 7 CHECK (stock_days BETWEEN 1 AND 365);
CREATE TABLE IF NOT EXISTS stock_alert_runs (
    account_id int REFERENCES accounts(id), source text, threshold int, snap_at timestamptz NOT NULL,
    PRIMARY KEY(account_id,source,threshold)
);
CREATE TABLE IF NOT EXISTS stock_alert_state (
    account_id int REFERENCES accounts(id), source text, threshold int, nm_id bigint, is_low boolean NOT NULL,
    PRIMARY KEY(account_id,source,threshold,nm_id)
);
ALTER TABLE notify_queue ADD COLUMN IF NOT EXISTS account_id int;
ALTER TABLE notify_queue ADD COLUMN IF NOT EXISTS kind text;
