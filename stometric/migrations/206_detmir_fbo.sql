CREATE TABLE dm_fbo_samples (
    account_id integer NOT NULL REFERENCES accounts(id),
    slot timestamptz NOT NULL, observed_at timestamptz NOT NULL,
    PRIMARY KEY (account_id,slot)
);
CREATE TABLE dm_fbo_points (
    account_id integer NOT NULL, slot timestamptz NOT NULL,
    product_id bigint NOT NULL, variant text NOT NULL,
    stock bigint, price numeric, sku text, product_code text, title text,
    PRIMARY KEY (account_id,slot,product_id,variant),
    FOREIGN KEY (account_id,slot) REFERENCES dm_fbo_samples(account_id,slot)
);
CREATE TABLE dm_fbo_costs (
    account_id integer NOT NULL REFERENCES accounts(id), product_id bigint NOT NULL,
    variant text NOT NULL, valid_from date NOT NULL, cost numeric NOT NULL CHECK(cost>=0),
    expenses numeric CHECK(expenses>=0), PRIMARY KEY(account_id,product_id,variant,valid_from)
);
