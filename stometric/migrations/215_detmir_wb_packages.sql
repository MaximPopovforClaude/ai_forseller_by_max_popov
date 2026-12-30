CREATE FUNCTION dm_unit_economy(shop int, pid bigint, size_id text, on_day date, opening_observation date, wb_codes jsonb, wb_day date)
RETURNS TABLE (cost numeric, legacy_expenses numeric, path text, item_group text, kg numeric, litres numeric,
               version date, commission numeric, processing numeric, delivery numeric, return_fee numeric,
               wb_weight_day date, wb_size_day date, wb_cm text)
LANGUAGE sql STABLE AS $$
 SELECT c.cost,c.expenses,coalesce(t.path,profile.path),profile.item_group,profile.kg,profile.litres,v.version,t.commission,
        dm_weight_fee(t.processing,profile.kg,profile.litres),dm_weight_fee(t.delivery,profile.kg,profile.litres),
        dm_weight_fee(t.return_fee,profile.kg,profile.litres),
        CASE WHEN dm.kg IS NULL AND wb.kg IS NOT NULL THEN wb_day END,
        CASE WHEN dm.litres IS NULL AND wb.litres IS NOT NULL THEN wb_day END,
        CASE WHEN dm.litres IS NULL AND wb.litres IS NOT NULL
             THEN concat_ws(' × ',wb.cm->>0,wb.cm->>1,wb.cm->>2) END
 FROM (SELECT 1) anchor LEFT JOIN dm_tariff_for(shop,on_day) v ON true
 LEFT JOIN LATERAL (SELECT h.* FROM dm_product_tariffs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND h.valid_from<=on_day ORDER BY h.valid_from DESC LIMIT 1) p ON true
 LEFT JOIN LATERAL (SELECT
        (array_agg(h.tariff_path ORDER BY h.day DESC) FILTER(WHERE h.tariff_path IS NOT NULL))[1] tariff_path,
        (array_agg(h.item_group ORDER BY h.day DESC) FILTER(WHERE h.tariff_path IS NOT NULL))[1] item_group,
        (array_agg(h.weight_kg ORDER BY h.day DESC) FILTER(WHERE h.weight_kg>0))[1] weight_kg,
        (array_agg(h.litres ORDER BY h.day DESC) FILTER(WHERE h.litres>0))[1] litres
        FROM dm_product_details h
        WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id) AND h.day<=on_day
        ) cat ON true
 LEFT JOIN dm_product_tariffs fp ON (fp.account_id,fp.product_id,fp.variant,fp.valid_from)=(shop,pid,size_id,opening_observation)
 LEFT JOIN dm_product_details fc ON (fc.account_id,fc.product_id,fc.variant,fc.day)=(shop,pid,size_id,opening_observation)
 CROSS JOIN LATERAL (SELECT coalesce(p.path,cat.tariff_path,fp.path,fc.tariff_path) path,
        CASE WHEN p.path IS NOT NULL THEN p.item_group WHEN cat.tariff_path IS NOT NULL THEN cat.item_group
             WHEN fp.path IS NOT NULL THEN fp.item_group ELSE coalesce(cat.item_group,fc.item_group) END item_group,
        coalesce(p.weight_kg,cat.weight_kg,fp.weight_kg,fc.weight_kg) kg,
        coalesce(p.litres,cat.litres,fp.litres,fc.litres) litres) dm
 LEFT JOIN LATERAL (
     SELECT (pkg->>'kg')::numeric kg, pkg->'cm' cm,
            (pkg->'cm'->>0)::numeric*(pkg->'cm'->>1)::numeric*(pkg->'cm'->>2)::numeric/1000 litres
     FROM (
         SELECT (array_agg(wb_codes->b.code))[1] pkg
         FROM (
             SELECT h.barcodes FROM dm_products h
             WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
               AND (h.day<=on_day OR h.day=opening_observation OR (h.day=on_day+2 AND EXISTS (
                   SELECT FROM dm_opening_stock b WHERE (b.account_id,b.product_id,b.variant,b.day)
                                                      =(shop,pid,size_id,on_day))))
             ORDER BY (h.day<=on_day) DESC, h.day DESC LIMIT 1
         ) card CROSS JOIN LATERAL unnest(string_to_array(card.barcodes,',')) raw(code)
         CROSS JOIN LATERAL (SELECT btrim(raw.code) code) b
         WHERE wb_codes ? b.code
         HAVING count(DISTINCT (wb_codes->b.code->>'id'))=1
            AND bool_and(jsonb_typeof(wb_codes->b.code)='object')
     ) matched
 ) wb ON wb_day<=on_day AND wb_codes IS NOT NULL AND (dm.kg IS NULL OR dm.litres IS NULL)
 CROSS JOIN LATERAL (SELECT dm.path,dm.item_group,coalesce(dm.kg,wb.kg) kg,
                            coalesce(dm.litres,wb.litres) litres) profile
 LEFT JOIN LATERAL (
     SELECT CASE WHEN count(*)=1 THEN min(r.path) END path,
            CASE WHEN min(r.commission)=max(r.commission) THEN min(r.commission) END commission,
            CASE WHEN min(r.processing)=max(r.processing) THEN min(r.processing) END processing,
            CASE WHEN min(r.delivery)=max(r.delivery) THEN min(r.delivery) END delivery,
            CASE WHEN min(r.return_fee)=max(r.return_fee) THEN min(r.return_fee) END return_fee
     FROM dm_tariffs r WHERE (r.scope_id,r.version)=(v.scope_id,v.version)
       AND (lower(r.path)=lower(profile.path) OR starts_with(lower(r.path),lower(profile.path)||' / '))
 ) t ON true
 LEFT JOIN LATERAL (SELECT h.cost,h.expenses FROM dm_fbo_costs h WHERE (h.account_id,h.product_id,h.variant)=(shop,pid,size_id)
        AND (h.valid_from<=on_day OR h.valid_from=opening_observation)
        ORDER BY (h.valid_from<=on_day) DESC,h.valid_from DESC LIMIT 1) c ON true
$$;

CREATE OR REPLACE FUNCTION dm_unit_economy(shop int, pid bigint, size_id text, on_day date, opening_observation date)
RETURNS TABLE (cost numeric, legacy_expenses numeric, path text, item_group text, kg numeric, litres numeric,
               version date, commission numeric, processing numeric, delivery numeric, return_fee numeric)
LANGUAGE sql STABLE AS $$
 SELECT cost,legacy_expenses,path,item_group,kg,litres,version,commission,processing,delivery,return_fee
 FROM dm_unit_economy(shop,pid,size_id,on_day,opening_observation,NULL::jsonb,NULL::date)
$$;

