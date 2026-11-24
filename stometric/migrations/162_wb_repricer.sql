CREATE TABLE IF NOT EXISTS repricer_campaigns (
    account_id integer PRIMARY KEY REFERENCES accounts(id), settings jsonb NOT NULL,
    revision bigint NOT NULL DEFAULT 1, calculated_at timestamptz, calculated_slot text
);
CREATE TABLE IF NOT EXISTS repricer_items (
    account_id integer NOT NULL REFERENCES repricer_campaigns(account_id), nm_id bigint NOT NULL,
    settings jsonb NOT NULL, quote_id bigint, PRIMARY KEY(account_id,nm_id)
);
CREATE TABLE IF NOT EXISTS repricer_quotes (
    id bigserial PRIMARY KEY, account_id integer NOT NULL REFERENCES accounts(id), nm_id bigint NOT NULL,
    day date NOT NULL, revision bigint NOT NULL, digest text NOT NULL, details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), UNIQUE(account_id,nm_id,digest)
);
CREATE INDEX IF NOT EXISTS repricer_history ON repricer_quotes(account_id,nm_id,id DESC);
CREATE TABLE IF NOT EXISTS repricer_states (
    account_id integer NOT NULL REFERENCES accounts(id), strategy text NOT NULL, day date NOT NULL,
    state jsonb NOT NULL, PRIMARY KEY(account_id,strategy,day)
);
CREATE TABLE IF NOT EXISTS repricer_marks (
    id bigserial PRIMARY KEY, account_id integer NOT NULL REFERENCES accounts(id), nm_id bigint NOT NULL,
    quote_id bigint NOT NULL REFERENCES repricer_quotes(id), user_id integer NOT NULL REFERENCES users(id),
    mark text NOT NULL, note text NOT NULL, until_day date, own_price numeric, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS repricer_marks_recent ON repricer_marks(account_id,nm_id,id DESC);
CREATE TABLE IF NOT EXISTS repricer_approvals (
    nonce uuid PRIMARY KEY, quote_id bigint NOT NULL REFERENCES repricer_quotes(id),
    user_id integer NOT NULL REFERENCES users(id), settings_at timestamptz NOT NULL, expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS repricer_submissions (
    quote_id bigint PRIMARY KEY REFERENCES repricer_quotes(id), account_id integer NOT NULL REFERENCES accounts(id),
    nm_id bigint NOT NULL, user_id integer NOT NULL REFERENCES users(id), sent_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK(status IN ('dispatching','sent','uncertain','applied','rejected')),
    dispatch_nonce uuid NOT NULL UNIQUE, wb_id bigint, checked_at timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS repricer_one_pending ON repricer_submissions(account_id,nm_id)
    WHERE status IN ('dispatching','sent','uncertain');
CREATE TABLE IF NOT EXISTS repricer_anchors (
    account_id integer NOT NULL REFERENCES accounts(id), nm_id bigint NOT NULL, day date NOT NULL,
    observed_at timestamptz NOT NULL, seller_price numeric NOT NULL, PRIMARY KEY(account_id,nm_id,day)
);
