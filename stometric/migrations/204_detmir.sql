ALTER TABLE accounts DROP CONSTRAINT IF EXISTS accounts_marketplace_check;
ALTER TABLE accounts ADD CONSTRAINT accounts_marketplace_check CHECK (marketplace IN ('wb','ozon','ym','detmir'));

CREATE TABLE dm_connections (
    account_id integer PRIMARY KEY REFERENCES accounts(id), enc bytea NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now(), blocked_until timestamptz
);
CREATE TABLE dm_snapshots (
    account_id integer NOT NULL REFERENCES accounts(id), day date NOT NULL,
    observed_at timestamptz NOT NULL, PRIMARY KEY (account_id,day)
);
CREATE TABLE dm_products (
    account_id integer NOT NULL, day date NOT NULL, product_id bigint NOT NULL, variant text NOT NULL,
    sku text, product_code text, title text, barcodes text, status text, schemes text, contract text,
    base_price numeric, action_price numeric, fbo bigint, fbs bigint,
    PRIMARY KEY (account_id,day,product_id,variant),
    FOREIGN KEY (account_id,day) REFERENCES dm_snapshots(account_id,day)
);
CREATE TABLE dm_shipments (
    account_id integer NOT NULL REFERENCES accounts(id), shipment_id bigint NOT NULL, day date,
    created_day date, warehouse text, status text, cancelled boolean, items jsonb NOT NULL, source_updated text,
    PRIMARY KEY (account_id,shipment_id)
);
CREATE TABLE dm_orders (
    account_id integer NOT NULL REFERENCES accounts(id), order_id text NOT NULL,
    day date NOT NULL, status text NOT NULL, items jsonb NOT NULL,
    PRIMARY KEY (account_id,order_id)
);
CREATE INDEX dm_orders_by_day ON dm_orders(account_id,day);

