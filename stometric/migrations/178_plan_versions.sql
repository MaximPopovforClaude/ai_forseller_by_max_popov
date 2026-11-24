CREATE TABLE IF NOT EXISTS plan_versions (
    id bigserial PRIMARY KEY, account_id int NOT NULL REFERENCES accounts(id),
    title text NOT NULL, base_month date NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS plan_versions_account ON plan_versions(account_id,id);
ALTER TABLE plan_runs ADD COLUMN IF NOT EXISTS plan_id bigint NOT NULL DEFAULT 0;

ALTER TABLE plan_items ADD COLUMN IF NOT EXISTS plan_id bigint NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX IF NOT EXISTS plan_items_version_key ON plan_items(account_id,plan_id,nm_id);
CREATE TABLE IF NOT EXISTS draft_plan_items (
    LIKE plan_items INCLUDING DEFAULTS,
    PRIMARY KEY (account_id,plan_id,nm_id),
    FOREIGN KEY (account_id,plan_id) REFERENCES plan_versions(account_id,id)
);

ALTER TABLE plan_cells ADD COLUMN IF NOT EXISTS plan_id bigint NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX IF NOT EXISTS plan_cells_version_key ON plan_cells(account_id,plan_id,nm_id,month);
CREATE TABLE IF NOT EXISTS draft_plan_cells (
    LIKE plan_cells INCLUDING DEFAULTS,
    PRIMARY KEY (account_id,plan_id,nm_id,month),
    FOREIGN KEY (account_id,plan_id) REFERENCES plan_versions(account_id,id)
);

ALTER TABLE plan_cash ADD COLUMN IF NOT EXISTS plan_id bigint NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX IF NOT EXISTS plan_cash_version_key ON plan_cash(account_id,plan_id,month,field);
CREATE TABLE IF NOT EXISTS draft_plan_cash (
    LIKE plan_cash INCLUDING DEFAULTS,
    PRIMARY KEY (account_id,plan_id,month,field),
    FOREIGN KEY (account_id,plan_id) REFERENCES plan_versions(account_id,id)
);
