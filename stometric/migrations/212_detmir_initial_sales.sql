
CREATE INDEX dm_fbo_points_by_item ON dm_fbo_points(account_id,product_id,variant,slot) WHERE stock>=0;

CREATE VIEW dm_opening_fbo_sales AS
SELECT b.account_id,b.day AS opening_day,b.day+1 AS day,b.product_id,b.variant,b.article,b.qty AS opening_qty,
       p.slot AS closing_slot,p.stock AS closing_qty,p.sku,p.product_code,p.title,
       CASE WHEN p.stock IS NOT NULL THEN greatest(b.qty-p.stock,0) END AS qty,
       CASE WHEN p.stock IS NOT NULL THEN greatest(p.stock-b.qty,0) END AS replenished,
       coalesce(sale.price,cat.discounted_price,initial_price.price,p.discounted_price) AS price
FROM dm_opening_stock b
LEFT JOIN LATERAL (
    SELECT slot,stock,sku,product_code,title,discounted_price FROM dm_fbo_points n
    WHERE (n.account_id,n.product_id,n.variant)=(b.account_id,b.product_id,b.variant)
      AND n.slot >= (b.day+2)::timestamp AT TIME ZONE 'Europe/Moscow'
      AND n.slot < (b.day+3)::timestamp AT TIME ZONE 'Europe/Moscow' AND n.stock>=0
    ORDER BY n.slot LIMIT 1
) p ON true
LEFT JOIN LATERAL (
    SELECT price FROM dm_sale_prices h WHERE (h.account_id,h.product_id,h.variant)=(b.account_id,b.product_id,b.variant)
      AND h.valid_from<=b.day+1 ORDER BY h.valid_from DESC LIMIT 1
) sale ON true
LEFT JOIN dm_product_details cat ON (cat.account_id,cat.product_id,cat.variant,cat.day)=(b.account_id,b.product_id,b.variant,b.day+1)
LEFT JOIN dm_sale_prices initial_price ON (initial_price.account_id,initial_price.product_id,initial_price.variant,initial_price.valid_from)
                                        =(b.account_id,b.product_id,b.variant,b.day+2);

CREATE FUNCTION dm_unit_economy(shop int, pid bigint, size_id text, on_day date, opening_observation date)
RETURNS TABLE (cost numeric, legacy_expenses numeric, path text, item_group text, kg numeric, litres numeric,
               version date, commission numeric, processing numeric, delivery numeric, return_fee numeric)
LANGUAGE sql STABLE AS $$
 SELECT c.cost,c.expenses,t.path,profile.item_group,profile.kg,profile.litres,v.version,t.commission,
        dm_weight_fee(t.processing,profile.kg,profile.litres),dm_weight_fee(t.delivery,profile.kg,profile.litres),
        dm_weight_fee(t.return_fee,profile.kg,profile.litres)
 FROM (SELECT max(valid_from) version FROM dm_tariff_versions WHERE valid_from<=on_day) v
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
 LEFT JOIN dm_tariffs t ON (t.version,t.path)=(v.version,profile.path)
 LEFT JOIN LATERAL (SELECT h.cost,h.expenses FROM dm_fbo_costs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND (h.valid_from<=on_day OR h.valid_from=opening_observation)
        ORDER BY (h.valid_from<=on_day) DESC,h.valid_from DESC LIMIT 1) c ON true
$$;

CREATE OR REPLACE FUNCTION dm_unit_economy(shop int, pid bigint, size_id text, on_day date)
RETURNS TABLE (cost numeric, legacy_expenses numeric, path text, item_group text, kg numeric, litres numeric,
               version date, commission numeric, processing numeric, delivery numeric, return_fee numeric)
LANGUAGE sql STABLE AS $$
 SELECT * FROM dm_unit_economy(shop,pid,size_id,on_day,NULL::date)
$$;

