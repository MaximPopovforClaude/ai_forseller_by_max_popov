CREATE TABLE dm_opening_stock (
    account_id integer NOT NULL REFERENCES accounts(id),
    day date NOT NULL,
    product_id bigint NOT NULL,
    variant text NOT NULL,
    article text NOT NULL,
    qty bigint NOT NULL CHECK (qty >= 0),
    PRIMARY KEY (account_id,day,product_id,variant)
);

