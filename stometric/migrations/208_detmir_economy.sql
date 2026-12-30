CREATE TABLE dm_product_details (
    account_id integer NOT NULL, day date NOT NULL, product_id bigint NOT NULL, variant text NOT NULL,
    discounted_price numeric, article text, tariff_path text, item_group text, weight_kg numeric, litres numeric,
    PRIMARY KEY (account_id,day,product_id,variant),
    FOREIGN KEY (account_id,day,product_id,variant) REFERENCES dm_products ON DELETE CASCADE
);
CREATE VIEW dm_catalog_prices AS
    SELECT p.*,d.discounted_price,d.article,d.tariff_path,d.item_group,d.weight_kg,d.litres
    FROM dm_products p LEFT JOIN dm_product_details d USING(account_id,day,product_id,variant);

ALTER TABLE dm_fbo_points ADD COLUMN discounted_price numeric;

CREATE INDEX dm_product_history ON dm_products(account_id,product_id,variant,day DESC);

CREATE TABLE dm_sale_prices (
    account_id integer REFERENCES accounts(id), product_id bigint, variant text, valid_from date,
    price numeric NOT NULL CHECK (price > 0), PRIMARY KEY(account_id,product_id,variant,valid_from)
);
CREATE TABLE dm_tariff_versions (valid_from date PRIMARY KEY);
CREATE TABLE dm_tariffs (
    version date REFERENCES dm_tariff_versions, path text, category text NOT NULL,
    commission numeric NOT NULL, processing numeric[], delivery numeric[], return_fee numeric[],
    PRIMARY KEY(version,path)
);
CREATE TABLE dm_storage_rates (
    version date REFERENCES dm_tariff_versions, category text, warehouse text,
    grace int, turnover_threshold int, per_litre numeric, turnover_period int,
    PRIMARY KEY(version,category,warehouse)
);
CREATE TABLE dm_storage_exceptions (
    version date REFERENCES dm_tariff_versions, path text, item_group text, first_day date, last_day date,
    PRIMARY KEY(version,path,item_group,first_day)
);
CREATE TABLE dm_product_tariffs (
    account_id int REFERENCES accounts(id), product_id bigint, variant text, valid_from date,
    path text NOT NULL, item_group text, weight_kg numeric CHECK(weight_kg>0), litres numeric CHECK(litres>0),
    PRIMARY KEY(account_id,product_id,variant,valid_from)
);
CREATE TABLE dm_daily_charges (
    account_id int REFERENCES accounts(id), product_id bigint, variant text, day date,
    returns int NOT NULL CHECK(returns>=0), return_reversal numeric NOT NULL,
    tax numeric NOT NULL, other numeric NOT NULL, warehouses jsonb NOT NULL,
    PRIMARY KEY(account_id,product_id,variant,day)
);

CREATE FUNCTION dm_weight_fee(bands numeric[], kg numeric, litres numeric)
RETURNS numeric LANGUAGE sql IMMUTABLE STRICT AS $$
 SELECT least(bands[3],bands[1]+greatest(ceil(greatest(kg,litres/5))-1,0)*bands[2])
$$;

CREATE FUNCTION dm_unit_economy(shop int, pid bigint, size_id text, on_day date)
RETURNS TABLE (cost numeric, legacy_expenses numeric, path text, item_group text, kg numeric, litres numeric,
               version date, commission numeric, processing numeric, delivery numeric, return_fee numeric)
LANGUAGE sql STABLE AS $$
 SELECT c.cost,c.expenses,t.path,profile.item_group,profile.kg,profile.litres,v.version,t.commission,
        dm_weight_fee(t.processing,profile.kg,profile.litres),dm_weight_fee(t.delivery,profile.kg,profile.litres),
        dm_weight_fee(t.return_fee,profile.kg,profile.litres)
 FROM (SELECT max(valid_from) version FROM dm_tariff_versions WHERE valid_from<=on_day) v
 LEFT JOIN LATERAL (SELECT h.* FROM dm_product_tariffs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND h.valid_from<=on_day ORDER BY valid_from DESC LIMIT 1) p ON true
 LEFT JOIN LATERAL (SELECT h.tariff_path,h.item_group,h.weight_kg,h.litres FROM dm_product_details h
        WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id) AND day<=on_day
        ORDER BY day DESC LIMIT 1) cat ON true
 CROSS JOIN LATERAL (SELECT coalesce(p.path,cat.tariff_path) path,
        CASE WHEN p.path IS NULL THEN cat.item_group ELSE p.item_group END item_group,
        coalesce(p.weight_kg,cat.weight_kg) kg,coalesce(p.litres,cat.litres) litres) profile
 LEFT JOIN dm_tariffs t ON (t.version,t.path)=(v.version,profile.path)
 LEFT JOIN LATERAL (SELECT h.cost,h.expenses FROM dm_fbo_costs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND h.valid_from<=on_day ORDER BY valid_from DESC LIMIT 1) c ON true
$$;

CREATE FUNCTION dm_storage_charge(v date, article_path text, grp text, d date, litres numeric, warehouses jsonb)
RETURNS numeric LANGUAGE sql STABLE AS $$
 SELECT CASE WHEN warehouses IS NULL THEN NULL WHEN jsonb_array_length(warehouses)=0 THEN 0
   WHEN EXISTS(SELECT FROM dm_storage_exceptions e WHERE (e.version,e.path,e.item_group)=(v,article_path,grp)
       AND d BETWEEN e.first_day AND e.last_day) THEN 0
   ELSE (SELECT CASE WHEN count(fee)=count(*) THEN sum(fee) END FROM (
      SELECT CASE WHEN w.qty=0 OR r.per_litre=0 OR w.days_in_stock<=r.grace OR w.turnover<=r.turnover_threshold THEN 0
             WHEN grp IS NULL AND EXISTS (SELECT FROM dm_storage_exceptions e WHERE (e.version,e.path)=(v,article_path)
                     AND d BETWEEN e.first_day AND e.last_day) THEN NULL
             ELSE w.qty*litres*r.per_litre END fee
      FROM jsonb_to_recordset(warehouses) AS w(warehouse text,qty int,days_in_stock int,turnover numeric)
      LEFT JOIN dm_tariffs t ON (t.version,t.path)=(v,article_path)
      LEFT JOIN dm_storage_rates r ON (r.version,r.category,r.warehouse)=(v,t.category,w.warehouse)
   ) lines) END
$$;

