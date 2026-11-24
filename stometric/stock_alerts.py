"""Stock coverage for the same fulfilment scheme and fourteen complete Moscow days."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from .exclusions import excluded
from .product_observations import STOCK_SOURCES

WB_SALES = """SELECT nm_id AS nm, 1 AS qty,
    CASE lower(translate(trim(warehouse_type),'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ','абвгдеёжзийклмнопрстуфхцчшщъыьэюя'))
         WHEN 'fbo' THEN 'FBO' WHEN 'склад wb' THEN 'FBO' WHEN 'склад вб' THEN 'FBO' WHEN 'склад wildberries' THEN 'FBO'
         WHEN 'fbs' THEN 'FBS' WHEN 'склад продавца' THEN 'FBS' END AS scheme
    FROM sales WHERE account_id=%(shop)s AND sale_dt >= %(start)s AND sale_dt < %(end)s AND sale_id LIKE 'S%%'"""
OZ_SALES = """SELECT t.skus[1] AS nm, t.qty, upper(p.scheme) AS scheme FROM oz_transactions t
    LEFT JOIN oz_postings p ON p.account_id=t.account_id AND p.posting_number=t.posting_number AND p.sku=t.skus[1]
    WHERE t.account_id=%(shop)s AND t.op_day >= %(start)s AND t.op_day < %(end)s AND t.tx_type='orders'"""


def observe(c, shop, source, threshold):
    table, sku, qty, scheme, market = STOCK_SOURCES[source]
    last = c.execute("""SELECT max(snap_at) AS snap FROM balance_stock_runs WHERE account_id=%s AND source=%s
        AND snap_at >= now()-interval '24 hours'""", (shop, source)).fetchone()["snap"]
    if last is None:
        return 0
    end = last.astimezone(ZoneInfo("Europe/Moscow")).date()
    p = dict(shop=shop, source=source, threshold=threshold, snap=last, start=end-timedelta(days=14), end=end, scheme=scheme)
    history, date_col = ("sales","sale_dt") if market == "wb" else ("oz_transactions","op_day")
    p["collector"] = "sales" if market == "wb" else "oz_tx"
    if not c.execute(f"""SELECT 1 FROM collector_state WHERE account_id=%(shop)s AND collector=%(collector)s
        AND (last_ok_at AT TIME ZONE 'Europe/Moscow')::date >= %(end)s
        AND EXISTS (SELECT 1 FROM {history} WHERE account_id=%(shop)s AND {date_col} <= %(start)s)""", p).fetchone():
        return 0
    if not c.execute("""INSERT INTO stock_alert_runs AS r(account_id,source,threshold,snap_at)
        VALUES(%(shop)s,%(source)s,%(threshold)s,%(snap)s) ON CONFLICT(account_id,source,threshold)
        DO UPDATE SET snap_at=excluded.snap_at WHERE r.snap_at<excluded.snap_at RETURNING snap_at""", p).fetchone():
        return 0
    p["excluded"] = list(excluded(c, shop))
    return c.execute(f"""WITH sales_by_scheme AS ({WB_SALES if market=='wb' else OZ_SALES}), sold AS (
        SELECT nm, sum(qty) FILTER (WHERE scheme=%(scheme)s) AS sold FROM sales_by_scheme GROUP BY nm
        HAVING bool_and(scheme IS NOT NULL AND qty IS NOT NULL AND qty>0)
    ), stock AS (
        SELECT {sku} AS nm, sum({qty}) qty FROM {table}
        WHERE account_id=%(shop)s AND snap_at=%(snap)s AND NOT ({sku}=ANY(%(excluded)s::bigint[]))
        GROUP BY {sku} HAVING count({qty})=count(*) AND min({qty})>=0
    ), coverage AS (
        SELECT nm, qty, sold, qty*14.0/sold AS days FROM stock JOIN sold USING(nm) WHERE sold>0
    ), changed AS (
        INSERT INTO stock_alert_state AS s(account_id,source,threshold,nm_id,is_low)
        SELECT %(shop)s,%(source)s,%(threshold)s,nm,days<=%(threshold)s FROM coverage
        ON CONFLICT(account_id,source,threshold,nm_id) DO UPDATE SET is_low=excluded.is_low
          WHERE s.is_low IS DISTINCT FROM excluded.is_low RETURNING nm_id,is_low
    ) INSERT INTO news_events(account_id,kind,nm_id,created_at,data,ref)
    SELECT %(shop)s,'stock_low',nm,%(snap)s,jsonb_build_object('vc',coalesce(n.vendor_code,op.offer_id),
        'scheme',%(scheme)s::text,'qty',qty,'speed',sold/14.0,'days',days,'threshold',%(threshold)s::int),
        concat_ws(':','stock_low',%(shop)s::int,%(source)s::text,%(threshold)s::int,nm,%(snap)s::timestamptz)
    FROM coverage JOIN changed ON nm_id=nm AND is_low
    LEFT JOIN nomenclature n ON n.account_id=%(shop)s AND n.nm_id=nm
    LEFT JOIN oz_products op ON op.account_id=%(shop)s AND op.sku=nm ON CONFLICT DO NOTHING""", p).rowcount


def sync(c):
    subscriptions = c.execute("""SELECT DISTINCT a.id,a.marketplace,s.stock_days
        FROM notify_settings s JOIN users u ON u.id=s.user_id AND u.is_active
        JOIN memberships m ON m.user_id=u.id JOIN accounts a ON a.workspace_id=m.workspace_id AND a.is_active
        WHERE s.kinds->>'stock_low'='true' AND s.chat_id IS NOT NULL
        AND (m.shop_ids IS NULL OR a.id=ANY(m.shop_ids)) AND NOT(a.id=ANY(coalesce(s.muted_shops,'{}')))
        ORDER BY a.id,s.stock_days""").fetchall()
    for sub in subscriptions:
        for source, (_, _, _, _, market) in STOCK_SOURCES.items():
            if sub["marketplace"] == market:
                observe(c, sub["id"], source, sub["stock_days"])
                c.commit()
