CREATE TABLE IF NOT EXISTS market_product_reports (
    connection_id text NOT NULL,
    nm_id bigint NOT NULL,
    date_from date NOT NULL,
    date_to date NOT NULL,
    fetched_at timestamptz NOT NULL,
    data jsonb NOT NULL,
    carried_fields text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY(connection_id,nm_id,date_from,date_to)
);
CREATE INDEX IF NOT EXISTS market_product_recent ON market_product_reports(connection_id,nm_id,fetched_at DESC);

WITH batches AS MATERIALIZED (
    SELECT split_part(key,'|',2) AS connection_id,split_part(key,'|',4)::jsonb AS params,data,fetched_at
    FROM market_cache WHERE key ~ '^top-v6\|[a-f0-9]{16}\|[0-9]+\|\{"date_from": "[0-9-]+", "date_to": "[0-9-]+", "product_ids": "[0-9,]+"\}\|'
), history AS (
    SELECT b.connection_id,r AS data,(r->>'id')::bigint AS nm_id,(params->>'date_from')::date AS df,
        least((params->>'date_to')::date,CASE WHEN pg_input_is_valid(substring(b.data->>'notes' from 'по ([0-9]{4}-[0-9]{2}-[0-9]{2})'),'date')
             THEN substring(b.data->>'notes' from 'по ([0-9]{4}-[0-9]{2}-[0-9]{2})')::date END) AS dt,fetched_at
    FROM batches b CROSS JOIN LATERAL jsonb_array_elements(b.data->'rows') r
    WHERE r->>'id' ~ '^[0-9]{1,14}$' AND r->>'id'=ANY(string_to_array(params->>'product_ids',','))
      AND pg_input_is_valid(params->>'date_from','date') AND pg_input_is_valid(params->>'date_to','date')
      AND jsonb_strip_nulls(r) ?| ARRAY['vno','proceeds','orders','price','reviews','quantity','rating']
)
INSERT INTO market_product_reports(connection_id,nm_id,date_from,date_to,fetched_at,data)
SELECT DISTINCT ON(connection_id,nm_id,df,dt) connection_id,nm_id,df,dt,fetched_at,jsonb_strip_nulls(data)
FROM history WHERE df<=dt ORDER BY connection_id,nm_id,df,dt,fetched_at DESC
ON CONFLICT DO NOTHING;
