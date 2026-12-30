"""Dashboard-only order basis, per SKU/day; never rewrite the shared aggregate.

The funnel has no buyer-price total in our stored contract. Estimate it using
the same SKU/day statistics discount. Quantity costs scale by funnel quantity,
commission by funnel seller revenue. Missing inputs remain unknown, not zero.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import timedelta
from itertools import groupby, islice
from math import isfinite

KEYS = ("f_orders", "f_orders_sum", "f_orders_sum_spp", "f_cost_orders",
        "f_commission_offer_orders", "f_logistics_orders", "f_vat_orders", "f_vat_deduct_orders")
SPP_ROW = 121


def number(value):
    if value is None:
        return None
    n = float(value)
    return n if isfinite(n) else None


def ratio(row, amount, base):
    a, b = number(row.get(amount)), number(row.get(base))
    return a / b if a is not None and b is not None and b > 0 else None


def product(amount, unit):
    if amount == 0:
        return 0.0
    return round(float(amount) * float(unit), 2) if amount is not None and unit is not None else None


def cost_history(c, shop, end, nm_ids=None):
    """Small dated manual-cost history; no raw order scans or future cost fallback."""
    out = defaultdict(list)
    flt = " AND nm_id=ANY(%s)" if nm_ids else ""
    for r in c.execute("SELECT nm_id, valid_from, cost FROM cost_price WHERE account_id=%s AND valid_from<=%s"
                       + flt + " ORDER BY nm_id, valid_from", (shop, end) + ((list(nm_ids),) if nm_ids else ())):
        out[r['nm_id']].append((r['valid_from'], number(r['cost'])))
    return out


def day_receipts(c, shop, start, end):
    from ..config import today_msk
    return c.execute("""SELECT row_date,CASE WHEN row_date=%s OR
                              ((data->>'as_of')::timestamptz AT TIME ZONE 'Europe/Moscow')::date > row_date
                              THEN data->'orders' END AS orders FROM raw_rows
                     WHERE account_id=%s AND source='funnel_day_orders' AND row_date BETWEEN %s AND %s
                     ORDER BY row_date""", (today_msk(), shop, start, end))


def report_rows(c, shop, start, end, nm_ids, rows):
    """Use the exact SKU set from a fully paginated day, including before the next aggregate rebuild."""
    from ..exclusions import excluded
    reports = iter(day_receipts(c, shop, start, end))
    report = next(reports, None)
    if report is None:
        yield from rows                                                                  
        return
    ignore = excluded(c, shop)
    selection = set(nm_ids) if nm_ids else None
    groups = groupby(rows, key=lambda r: r['day'])
    current = next(groups, None)
    day = start
    while day <= end:
        items = current[1] if current and current[0] == day else ()
        if report and report['row_date'] == day:
            known = report['orders'] is not None
            values = {int(nm): pair for nm, pair in (report['orders'] or {}).items()
                      if int(nm) not in ignore and (selection is None or int(nm) in selection)}
            emitted = False
            for row in items:
                qty, amount = values.pop(row['nm_id'], (0, 0)) if known else (None, None)
                yield {**row, 'f_orders': qty, 'f_orders_sum': amount}
                emitted = True
            for nm, (qty, amount) in values.items():
                yield {'day': day, 'nm_id': nm, 'f_orders': qty, 'f_orders_sum': amount}
                emitted = True
            if not emitted:
                yield {'day': day, 'f_orders': 0 if known else None, 'f_orders_sum': 0 if known else None}
            report = next(reports, None)
        elif current and current[0] == day:
            yield from items
        else:
            yield {'day': day}                                                                  
        if current and current[0] == day:
            current = next(groups, None)
        day += timedelta(days=1)


def project(row, costs, *, vat_enabled):
    out = dict(row)
    qty, revenue = number(row.get('f_orders')), number(row.get('f_orders_sum'))
    if qty is not None and qty < 0:
        qty = None
    if revenue is not None and revenue < 0:
        revenue = None
    if qty == 0 and revenue not in (0, None):
        qty = revenue = None
    out.update(f_orders=qty, f_orders_sum=revenue)
    discount = ratio(row, 'orders_sum_spp', 'orders_sum')
    if discount is not None and not 0 <= discount <= 1:
        discount = None
    out['f_orders_sum_spp'] = product(revenue, discount)
    history = costs.get(row.get('nm_id'), [])
    i = bisect_right(history, row['day'], key=lambda item: item[0]) - 1
    unit_cost = history[i][1] if i >= 0 else ratio(row, 'cost_orders', 'orders')
    out['f_cost_orders'] = product(qty, unit_cost)
    out['f_commission_offer_orders'] = product(revenue, ratio(row, 'commission_offer_orders', 'orders_sum'))
    log_unit = number(row.get('logistics_avg_orders'))
    if log_unit is None:
        log_unit = ratio(row, 'logistics_orders', 'orders')
    if log_unit is None:
        log_unit = number(row.get('funnel_logistics_unit'))
    out['f_logistics_orders'] = product(qty, log_unit)
    vat = ratio(row, 'vat_orders', 'orders_sum_spp') if vat_enabled else 0.0
    cost_vat = ratio(row, 'vat_deduct_orders', 'cost_orders') if vat_enabled else 0.0
    if vat is None:
        vat = number(row.get('funnel_vat_share'))
    if cost_vat is None:
        cost_vat = number(row.get('funnel_vat_share'))
    out['f_vat_orders'] = 0.0 if not vat_enabled or vat == 0 else product(out['f_orders_sum_spp'], vat)
    out['f_vat_deduct_orders'] = 0.0 if not vat_enabled else product(out['f_cost_orders'], cost_vat)
    return out


def _showcase_discounts(c, shop, day, nms):
    """Same-day price pairs, as in the daily SPP table. Never use today's price for a past order."""
    if not nms or getattr(c, "frozen_plan", False) is True:
        return {}
    return {r['nm_id']: float(r['discount']) for r in c.execute("""
        SELECT DISTINCT ON (nm_id) nm_id, price / seller_price AS discount
        FROM (
            SELECT nm_id, checked_at, price, seller_price FROM wb_showcase_hours
            WHERE account_id=%(shop)s AND nm_id=ANY(%(nms)s)
              AND hour_msk >= %(day)s AND hour_msk < %(end)s
            UNION ALL
            SELECT nm_id, at AS checked_at, price, seller_price FROM wb_showcase_hist
            WHERE account_id=%(shop)s AND nm_id=ANY(%(nms)s)
              AND at >= (%(day)s::timestamp AT TIME ZONE 'Europe/Moscow')
              AND at < (%(end)s::timestamp AT TIME ZONE 'Europe/Moscow')
        ) observed WHERE price>0 AND seller_price>=price
        ORDER BY nm_id, checked_at DESC
        """, dict(shop=shop, nms=nms, day=day, end=day+timedelta(days=1)))}


def finance_rows(c, shop, rows, costs, *, vat_enabled, financial=True):
    """Repair missing projections using dated evidence; keep the statistical rows intact."""
    for day, group in groupby(rows, key=lambda row: row['day']):
        while True:
            batch = [project(row, costs, vat_enabled=vat_enabled) for row in islice(group, 256)]
            if not batch:
                break
            needs = [r for r in batch if r.get('nm_id') and (r['f_orders_sum'] or 0) > 0
                     and (r['f_orders_sum_spp'] is None or financial and r['f_commission_offer_orders'] is None)]
            if needs:
                                                                                               
                evidence = {r['nm_id']: r for r in c.execute("""
                    SELECT w.nm_id, a.discount, (t.data->>'paidStorageKgvp')::numeric/100 AS commission
                    FROM unnest(%s::bigint[]) AS w(nm_id)
                    LEFT JOIN LATERAL (
                      SELECT CASE WHEN count(o.price_with_disc)=count(*) AND count(o.finished_price)=count(*)
                        THEN sum(o.finished_price)/nullif(sum(o.price_with_disc),0) END AS discount
                      FROM orders o WHERE o.account_id=%s AND o.nm_id=w.nm_id AND o.order_dt>=%s AND o.order_dt<%s
                    ) a ON TRUE
                    LEFT JOIN nomenclature n ON n.account_id=%s AND n.nm_id=w.nm_id
                    LEFT JOIN LATERAL (
                      SELECT tr.data FROM raw_rows tr
                      WHERE tr.account_id=n.account_id AND tr.source='tariffs_commission'
                        AND tr.row_key BETWEEN n.subject_id::text || '|' AND n.subject_id::text || '|' || to_char(%s::date,'YYYY-MM-DD')
                        AND tr.row_date<=%s AND tr.row_key=n.subject_id::text || '|' || to_char(tr.row_date,'YYYY-MM-DD')
                      ORDER BY tr.row_key DESC LIMIT 1
                    ) t ON TRUE
                    """, ([r['nm_id'] for r in needs], shop, day, day + timedelta(days=1), shop, day, day))}
                missing = []
                for r in needs:
                    share = number((evidence.get(r['nm_id']) or {}).get('discount'))
                    if r['f_orders_sum_spp'] is None and (share is None or not 0 <= share <= 1):
                        missing.append(r['nm_id'])
                samples = _showcase_discounts(c, shop, day, missing)
                for r in needs:
                    item = evidence.get(r['nm_id']) or {}
                    discount, rate = number(item.get('discount')), number(item.get('commission'))
                    if r['nm_id'] in samples:
                        discount = samples[r['nm_id']]
                        r['showcase_orders'] = r['f_orders']
                    if r['f_orders_sum_spp'] is None and discount is not None and 0 <= discount <= 1:
                        r['f_orders_sum_spp'] = product(r['f_orders_sum'], discount)
                        if vat_enabled:
                            vat = ratio(r, 'vat_orders', 'orders_sum_spp')
                            r['f_vat_orders'] = product(r['f_orders_sum_spp'], vat if vat is not None else r.get('funnel_vat_share'))
                    if financial and r['f_commission_offer_orders'] is None and rate is not None and 0 <= rate <= 1:
                        r['f_commission_offer_orders'] = product(r['f_orders_sum'], rate)
            yield from batch


def sum_strict(rows, periods):
    """Delegate compensated sums, but invalidate incomplete funnel totals."""
    from .dash5 import _period_sums
    missing = {col: set() for col in periods}

    def checked():
        for row in rows:
            absent = {key for key in KEYS if row.get(key) is None}
            for col, (start, end) in periods.items():
                if start <= row['day'] <= end:
                    missing[col].update(absent)
            yield row

    totals = _period_sums(checked(), periods)
    for col, total in totals.items():
        for key in KEYS:
            if key not in total or key in missing[col]:
                total[key] = None
    return totals
