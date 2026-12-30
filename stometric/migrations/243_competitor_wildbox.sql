

CREATE TABLE IF NOT EXISTS competitor_wildbox_values (
    account_id bigint NOT NULL REFERENCES accounts(id),
    nm_id bigint NOT NULL,
    date_from date NOT NULL,
    date_to date NOT NULL CHECK (date_to >= date_from AND date_to - date_from < 366),
    vno numeric(16,2) CHECK (vno >= 0),
    cerebro_proceeds numeric(16,2) CHECK (cerebro_proceeds >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (vno IS NOT NULL OR cerebro_proceeds IS NOT NULL),
    PRIMARY KEY (account_id, date_from, date_to, nm_id)
);

