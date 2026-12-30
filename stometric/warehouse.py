"""Product stock and demand behind the WB warehouse planning screen."""
from datetime import datetime, time, timedelta

from .agg import buyout
from .balance import MSK
from .balance_sources import stock_run
from .config import today_msk
from .sheets.svodwb import _buyout_last4


def report(c, shop):
    today = today_msk()
    cutoff = datetime.combine(today + timedelta(days=1), time.min, MSK)
    fbo_at, fbo_complete = stock_run(c, shop, "stocks_wb", "stocks_wb_snap", cutoff)
    fbs_at, fbs_complete = stock_run(c, shop, "stocks_seller", "stocks_seller_snap", cutoff)
    by_order = buyout.needed(c, shop)
    rates, shop_rate = buyout.by_orders(c, shop) if by_order else (_buyout_last4(c, shop), None)
    rows = c.execute("""
        WITH fbo AS (
          SELECT nm_id, CASE WHEN count(quantity)=count(*) THEN sum(quantity) END AS stock, CASE WHEN count(in_way_to_client)=count(*) THEN sum(in_way_to_client) END AS outbound,
                 CASE WHEN count(in_way_from_client)=count(*) THEN sum(in_way_from_client) END AS inbound FROM stocks_wb_snap
          WHERE account_id=%(shop)s AND snap_at=%(fbo)s GROUP BY nm_id
        ), fbs AS (
          SELECT nm_id, CASE WHEN count(quantity)=count(*) THEN sum(quantity) END AS seller FROM stocks_seller_snap
          WHERE account_id=%(shop)s AND snap_at=%(fbs)s GROUP BY nm_id
        ), demand AS (
          SELECT (data->>'nmID')::bigint AS nm_id, data->'metrics' AS m FROM raw_rows
          WHERE account_id=%(shop)s AND source='stocks_report:28' AND row_date=(
            SELECT max(row_date) FROM raw_rows WHERE account_id=%(shop)s AND source='stocks_report:28')
        ), orders AS (
          SELECT nm_id,sum((data->>'orders')::numeric) AS orders FROM agg_nm_day
          WHERE account_id=%(shop)s AND day BETWEEN %(today)s::date-28 AND %(today)s::date-1 GROUP BY nm_id
        ), ids AS (
          SELECT nm_id FROM nomenclature WHERE account_id=%(shop)s UNION SELECT nm_id FROM fbo
          UNION SELECT nm_id FROM fbs UNION SELECT nm_id FROM demand UNION SELECT nm_id FROM orders
        )
        SELECT i.nm_id,n.vendor_code,n.title,fbs.seller,fbo.stock,fbo.outbound,fbo.inbound,o.orders,
               fbo.nm_id IS NOT NULL AS fbo_seen,fbs.nm_id IS NOT NULL AS fbs_seen,d.m
        FROM ids i LEFT JOIN nomenclature n ON n.account_id=%(shop)s AND n.nm_id=i.nm_id
        LEFT JOIN fbo ON fbo.nm_id=i.nm_id LEFT JOIN fbs ON fbs.nm_id=i.nm_id LEFT JOIN demand d ON d.nm_id=i.nm_id LEFT JOIN orders o ON o.nm_id=i.nm_id
        WHERE i.nm_id IS NOT NULL ORDER BY i.nm_id
        """,
        {"shop": shop, "fbo": fbo_at, "fbs": fbs_at, "today": today}).fetchall()
    for row in rows:
        metrics = row.pop("m") or {}
        missing = metrics.get("officeMissingTime")
        if not row.pop("fbo_seen") and fbo_complete:
            row.update(stock=0, outbound=0, inbound=0)
        if not row.pop("fbs_seen") and fbs_complete:
            row["seller"] = 0
        row.update(buyout=rates.get(row["nm_id"], shop_rate),
                   avg=metrics.get("avgOrders"), own=None,
                   missing=(missing.get("days",0) + missing.get("hours",0)/24) if missing else None)
    return {"rows": rows, "fbo_at": fbo_at, "fbs_at": fbs_at}
