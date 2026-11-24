"""Freeze the available local evidence alongside a keyword observation. No provider calls."""
from datetime import timedelta

KINDS = "('ad_kw_bid','ad_kw_minus','ad_kw_status')"


def restore(c, shop):
    days = c.execute(f"""SELECT DISTINCT (detected_at AT TIME ZONE 'Europe/Moscow')::date AS day
        FROM card_changes WHERE account_id=%s AND kind IN {KINDS} AND NOT(new_value ? 'metrics')
        AND detected_at>=now()-interval '60 days' ORDER BY day DESC""", (shop,)).fetchall()
    for row in days:
        capture(c, shop, day=row['day'])
        c.commit()


def capture(c, shop, at=None, *, day=None):
                                                                                       
                                                                                           
    if (at is None) == (day is None):
        raise ValueError("Select one observation or one historical day")
    when = "detected_at=%(at)s" if at else """detected_at >= (%(day)s::timestamp AT TIME ZONE 'Europe/Moscow')
        AND detected_at < (%(next_day)s::timestamp AT TIME ZONE 'Europe/Moscow')"""
    fields = ("clicks", "orders", "spend")
    sums = ", ".join(
        f"""CASE WHEN bool_and(CASE WHEN k.observed_fields IS NULL THEN k.{field}<>0
                      ELSE '{field}'=ANY(k.observed_fields) END) THEN sum(k.{field}) END AS {field}"""
        for field in fields)
    return c.execute(f"""WITH ev AS MATERIALIZED (
        SELECT id,nm_id,kind,detected_at,old_value->'value' old,new_value->'value' new,
            (new_value->>'advert_id')::bigint ad,new_value->>'query' query,
            (detected_at AT TIME ZONE 'Europe/Moscow')::date AS day FROM card_changes
        WHERE account_id=%(shop)s AND kind IN {KINDS} AND {when} AND NOT (new_value ? 'metrics')
    ), products AS MATERIALIZED (SELECT DISTINCT nm_id,day FROM ev),
    economy AS (
        SELECT p.*, e.unit_margin,e.unit_logistics,b.buyout FROM products p
        LEFT JOIN LATERAL (
            SELECT CASE WHEN bool_and((data->>'cost_orders')::numeric>0 AND data->>'cost_orders' IS NOT NULL
                AND data->>'orders_sum' IS NOT NULL AND data->>'commission_offer_orders' IS NOT NULL
                AND data->>'logistics_orders' IS NOT NULL)
              THEN sum((data->>'orders_sum')::numeric-(data->>'cost_orders')::numeric
                  -(data->>'commission_offer_orders')::numeric)/sum((data->>'orders')::numeric) END unit_margin,
              sum((data->>'logistics_orders')::numeric)/sum((data->>'orders')::numeric) unit_logistics
            FROM agg_nm_day WHERE account_id=%(shop)s AND nm_id=p.nm_id AND day>=p.day-7 AND day<p.day
              AND (data->>'orders')::numeric>0
              AND EXISTS (SELECT 1 FROM agg_state WHERE account_id=%(shop)s AND name='nm_day'
                          AND covered_from<=p.day-7 AND covered_to>=p.day-1)
              AND NOT EXISTS (SELECT 1 FROM collector_state WHERE account_id=%(shop)s AND collector='_cost_rebuild'
                              AND cursor<>'{{}}'::jsonb)
        ) e ON true
        LEFT JOIN (SELECT d.day,(w.data->>'nm_id')::bigint nm_id,
             CASE WHEN sum((w.data->>'deliveries')::numeric)>=5 THEN greatest(0,1-
                    sum(coalesce((w.data->>'returns')::numeric,0))/sum((w.data->>'deliveries')::numeric)) END buyout
             FROM (SELECT DISTINCT day FROM products) d JOIN agg_real_week w ON w.account_id=%(shop)s
              AND w.data->>'date_from'>=(d.day-28)::text AND w.data->>'date_to'<d.day::text GROUP BY 1,2
        ) b USING(nm_id,day)
    ), keys AS (SELECT DISTINCT ad,nm_id,query,day FROM ev), stats AS (
        SELECT e.*,k.* FROM keys e LEFT JOIN LATERAL (
            SELECT count(*) AS days, CASE WHEN count(k.views)=count(*) AND NOT bool_or(
                   coalesce(ds.data#>>'{{fields,settings.payment_type}}','')='cpc') THEN sum(k.views) END views,{sums}
            FROM wb_ad_kw_daily k LEFT JOIN wb_ad_daily_state ds ON ds.account_id=k.account_id AND ds.advert_id=k.advert_id
                AND ds.day=k.day AND ds.source='campaign' WHERE k.account_id=%(shop)s AND k.advert_id=e.ad AND k.nm_id=e.nm_id
              AND k.query=e.query AND k.day>=e.day-7 AND k.day<e.day
              AND length(e.query)<300
        ) k ON true
    ) UPDATE card_changes c SET new_value=c.new_value || jsonb_build_object('metrics',jsonb_build_object(
        'candidate', ev.kind='ad_kw_bid' OR (ev.kind='ad_kw_minus' AND ev.new='true'::jsonb)
             OR (ev.kind='ad_kw_status' AND ev.old<>'null'::jsonb AND ev.new='"excluded"'::jsonb),
        'history',%(history)s::boolean,'month',(date_trunc('month',ev.day)-interval '1 month')::date,
        'frequency',q.frequency,'start',ev.day-7,'end',ev.day-1,'days',s.days,'views',s.views,
        'clicks',s.clicks,'orders',s.orders,'spend',s.spend,
        'profit',CASE WHEN s.days=7 THEN round(s.orders*(e.unit_margin*e.buyout-e.unit_logistics)-s.spend,2) END))
    FROM ev JOIN accounts a ON a.id=%(shop)s JOIN stats s USING(ad,nm_id,query,day)
    JOIN economy e USING(nm_id,day)
    LEFT JOIN query_months q ON q.workspace_id=a.workspace_id AND q.query=ev.query
       AND q.month=(date_trunc('month',ev.day)-interval '1 month')::date
       AND (%(history)s::boolean OR q.fetched_at<=ev.detected_at)
    WHERE c.id=ev.id AND NOT(c.new_value ? 'metrics')""",
    {"shop":shop, "at":at, "history":at is None, "day":day, "next_day":day+timedelta(days=1) if day else None}).rowcount


def board_fields(row):
    if row["kind"] not in ("ad_kw_bid","ad_kw_status","ad_kw_minus"):
        return {}
    m = (row["new_value"] or {}).get("metrics")
    if not m:
        return {"note":"Показатели ключа пока не подготовлены."}
    def fmt(key):
        value = m.get(key)
        return "—" if value is None else f"{value:,.0f}".replace(",", " ")
    note = (f"Частотность фразы Wildbox за {m['month'][:7]} · {fmt('frequency')}. "
            f"{m['start']} — {m['end']} · данные за {m['days']} из 7 дней. "
            f"Показы {fmt('views')} · клики {fmt('clicks')} · заказы {fmt('orders')} · расход {fmt('spend')} ₽. "
            f"Оценка прибыли до налога, если заказы пришлись на этот артикул · {fmt('profit')} ₽. "
            "Учтены выкуп, себестоимость, комиссия, логистика и расход ключа. Фактический состав связанных покупок по ключу неизвестен.")
    if m['history']:
        note += " Восстановлено из истории."
    return {"keyword":{k:m[k] for k in ("candidate","frequency","views")}, "note":note}
