ALTER TABLE dm_sale_prices ADD COLUMN base_price numeric CHECK (base_price>0),
    ADD COLUMN discount_pct numeric CHECK(discount_pct BETWEEN 0 AND 100);

CREATE TABLE dm_file_imports (
    id bigserial PRIMARY KEY, account_id integer NOT NULL REFERENCES accounts(id),
    kind text NOT NULL, file_name text NOT NULL, digest text NOT NULL, effective_day date NOT NULL,
    positions integer NOT NULL, applied_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(account_id,kind,digest,effective_day)
);
CREATE TABLE dm_shipment_documents (
    account_id integer NOT NULL REFERENCES accounts(id), doc_number text NOT NULL, doc_day date NOT NULL,
    received_day date, items jsonb NOT NULL, PRIMARY KEY(account_id,doc_day,doc_number)
);


ALTER TABLE dm_tariffs DROP CONSTRAINT dm_tariffs_version_fkey;
ALTER TABLE dm_storage_rates DROP CONSTRAINT dm_storage_rates_version_fkey;
ALTER TABLE dm_storage_exceptions DROP CONSTRAINT dm_storage_exceptions_version_fkey;
ALTER TABLE dm_tariff_versions ADD COLUMN scope_id integer NOT NULL DEFAULT 0, DROP CONSTRAINT dm_tariff_versions_pkey, ADD PRIMARY KEY(scope_id,valid_from);
ALTER TABLE dm_tariffs ADD COLUMN scope_id integer NOT NULL DEFAULT 0, DROP CONSTRAINT dm_tariffs_pkey, ADD PRIMARY KEY(scope_id,version,path);
ALTER TABLE dm_storage_rates ADD COLUMN scope_id integer NOT NULL DEFAULT 0, DROP CONSTRAINT dm_storage_rates_pkey, ADD PRIMARY KEY(scope_id,version,category,warehouse);
ALTER TABLE dm_storage_exceptions ADD COLUMN scope_id integer NOT NULL DEFAULT 0, DROP CONSTRAINT dm_storage_exceptions_pkey, ADD PRIMARY KEY(scope_id,version,path,item_group,first_day);
ALTER TABLE dm_tariffs ADD FOREIGN KEY(scope_id,version) REFERENCES dm_tariff_versions(scope_id,valid_from);
ALTER TABLE dm_storage_rates ADD FOREIGN KEY(scope_id,version) REFERENCES dm_tariff_versions(scope_id,valid_from);
ALTER TABLE dm_storage_exceptions ADD FOREIGN KEY(scope_id,version) REFERENCES dm_tariff_versions(scope_id,valid_from);

CREATE FUNCTION dm_tariff_for(shop integer,on_day date) RETURNS TABLE(scope_id integer,version date)
LANGUAGE sql STABLE AS $$
 SELECT v.scope_id,v.valid_from FROM dm_tariff_versions v WHERE v.scope_id IN (0,shop) AND v.valid_from<=on_day
 ORDER BY v.valid_from DESC,v.scope_id DESC LIMIT 1
$$;

CREATE OR REPLACE FUNCTION dm_unit_economy(shop int, pid bigint, size_id text, on_day date, opening_observation date)
RETURNS TABLE (cost numeric, legacy_expenses numeric, path text, item_group text, kg numeric, litres numeric,
               version date, commission numeric, processing numeric, delivery numeric, return_fee numeric)
LANGUAGE sql STABLE AS $$
 SELECT c.cost,c.expenses,t.path,profile.item_group,profile.kg,profile.litres,v.version,t.commission,
        dm_weight_fee(t.processing,profile.kg,profile.litres),dm_weight_fee(t.delivery,profile.kg,profile.litres),
        dm_weight_fee(t.return_fee,profile.kg,profile.litres)
 FROM (SELECT 1) anchor LEFT JOIN dm_tariff_for(shop,on_day) v ON true
 LEFT JOIN LATERAL (SELECT h.* FROM dm_product_tariffs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND h.valid_from<=on_day ORDER BY h.valid_from DESC LIMIT 1) p ON true
 LEFT JOIN LATERAL (SELECT h.tariff_path,h.item_group,h.weight_kg,h.litres FROM dm_product_details h
        WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id) AND h.day<=on_day
        ORDER BY h.day DESC LIMIT 1) cat ON true
 LEFT JOIN dm_product_tariffs fp ON (fp.account_id,fp.product_id,fp.variant,fp.valid_from)=(shop,pid,size_id,opening_observation)
 LEFT JOIN dm_product_details fc ON (fc.account_id,fc.product_id,fc.variant,fc.day)=(shop,pid,size_id,opening_observation)
 CROSS JOIN LATERAL (SELECT coalesce(p.path,cat.tariff_path,fp.path,fc.tariff_path) path,
        CASE WHEN p.path IS NOT NULL THEN p.item_group WHEN cat.tariff_path IS NOT NULL THEN cat.item_group
             WHEN fp.path IS NOT NULL THEN fp.item_group ELSE coalesce(cat.item_group,fc.item_group) END item_group,
        coalesce(p.weight_kg,cat.weight_kg,fp.weight_kg,fc.weight_kg) kg,
        coalesce(p.litres,cat.litres,fp.litres,fc.litres) litres) profile
 LEFT JOIN dm_tariffs t ON (t.scope_id,t.version,t.path)=(v.scope_id,v.version,profile.path)
 LEFT JOIN LATERAL (SELECT h.cost,h.expenses FROM dm_fbo_costs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND (h.valid_from<=on_day OR h.valid_from=opening_observation)
        ORDER BY (h.valid_from<=on_day) DESC,h.valid_from DESC LIMIT 1) c ON true
$$;

CREATE FUNCTION dm_storage_charge(shop integer,v date, article_path text, grp text, d date, litres numeric, warehouses jsonb)
RETURNS numeric LANGUAGE sql STABLE AS $$
 SELECT CASE WHEN warehouses IS NULL THEN NULL WHEN jsonb_array_length(warehouses)=0 THEN 0
   WHEN EXISTS(SELECT FROM dm_storage_exceptions e WHERE (e.scope_id,e.version,e.path,e.item_group)=(scope.scope_id,v,article_path,grp)
       AND d BETWEEN e.first_day AND e.last_day) THEN 0
   ELSE (SELECT CASE WHEN count(fee)=count(*) THEN sum(fee) END FROM (
      SELECT CASE WHEN w.qty=0 OR r.per_litre=0 OR w.days_in_stock<=r.grace OR w.turnover<=r.turnover_threshold THEN 0
             WHEN grp IS NULL AND EXISTS (SELECT FROM dm_storage_exceptions e WHERE (e.scope_id,e.version,e.path)=(scope.scope_id,v,article_path)
                     AND d BETWEEN e.first_day AND e.last_day) THEN NULL
             ELSE w.qty*litres*r.per_litre END fee
      FROM jsonb_to_recordset(warehouses) AS w(warehouse text,qty int,days_in_stock int,turnover numeric)
      LEFT JOIN dm_tariffs t ON (t.scope_id,t.version,t.path)=(scope.scope_id,v,article_path)
      LEFT JOIN dm_storage_rates r ON (r.scope_id,r.version,r.category,r.warehouse)=(scope.scope_id,v,t.category,w.warehouse)
   ) lines) END FROM (SELECT 1) anchor LEFT JOIN dm_tariff_for(shop,v) scope ON true
$$;

CREATE OR REPLACE FUNCTION dm_storage_charge(v date, article_path text, grp text, d date, litres numeric, warehouses jsonb)
RETURNS numeric LANGUAGE sql STABLE AS $$
 SELECT dm_storage_charge(0,v,article_path,grp,d,litres,warehouses)
$$;

