
CREATE TABLE wb_showcase_hours (
    account_id integer NOT NULL REFERENCES accounts(id),
    nm_id bigint NOT NULL,
    hour_msk timestamp NOT NULL,
    checked_at timestamptz NOT NULL,
    price numeric NOT NULL CHECK (price > 0),
    seller_price numeric NOT NULL CHECK (seller_price > 0),
    PRIMARY KEY (account_id, hour_msk, nm_id)
);
INSERT INTO wb_showcase_hours(account_id,nm_id,hour_msk,checked_at,price,seller_price)
SELECT account_id,nm_id,date_trunc('hour',checked_at AT TIME ZONE 'Europe/Moscow'),checked_at,price,seller_price
FROM wb_showcase WHERE price>0 AND seller_price>0;
