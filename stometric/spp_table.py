"""SPP from matched seller/buyer order prices, Moscow timestamps (WB statistics)."""
from datetime import timedelta


def table(c, shop, f, *, hourly=False):
    start, end = f['date_from'], f['date_to']
    if start > end or (end - start).days > 366:
        return {'columns': [], 'rows': [], 'empty': 'Выберите период не длиннее 367 дней.'}
                                                                             
                                                                           
    unit = 'hour' if hourly else 'day'
                                                               
    hour_samples = "" if getattr(c, 'frozen_plan', False) is True else """
            SELECT nm_id, hour_msk AS observed, checked_at, price, seller_price FROM wb_showcase_hours
            WHERE account_id=%(shop)s AND hour_msk >= %(start)s AND hour_msk < %(end)s
              AND (%(nms)s::bigint[] IS NULL OR nm_id=ANY(%(nms)s))
            UNION ALL"""
    data = c.execute(f"""SELECT subject, bucket::date AS day, extract(hour FROM bucket)::int AS hour,
            sum(orders) orders, count(*) FILTER (WHERE fallback) samples,
            bool_and(seller IS NOT NULL AND buyer IS NOT NULL) complete,
            sum(seller) seller, sum(buyer) buyer
        FROM (
          WITH ordered AS (
            SELECT nm_id, date_trunc(%(unit)s, order_dt) bucket,
                   max(data->>'subject') subject, count(*) orders,
                   bool_and(price_with_disc IS NOT NULL AND price_with_disc>0 AND
                            finished_price IS NOT NULL AND finished_price>=0) complete,
                   sum(price_with_disc) seller, sum(finished_price) buyer
            FROM orders WHERE account_id=%(shop)s AND order_dt >= %(start)s AND order_dt < %(end)s
              AND (%(nms)s::bigint[] IS NULL OR nm_id=ANY(%(nms)s))
            GROUP BY 1,2
          ), observations AS ({hour_samples}
            SELECT nm_id, at AT TIME ZONE 'Europe/Moscow' AS observed, at AS checked_at, price,seller_price FROM wb_showcase_hist
            WHERE account_id=%(shop)s AND at >= (%(start)s::timestamp AT TIME ZONE 'Europe/Moscow')
              AND at < (%(end)s::timestamp AT TIME ZONE 'Europe/Moscow') AND seller_price>0 AND price>0
              AND (%(nms)s::bigint[] IS NULL OR nm_id=ANY(%(nms)s))
          ), sampled AS (
            SELECT DISTINCT ON (nm_id, date_trunc(%(unit)s,observed)) nm_id,
                   date_trunc(%(unit)s,observed) bucket, price,seller_price
            FROM observations ORDER BY nm_id,date_trunc(%(unit)s,observed),checked_at DESC
          )
          SELECT coalesce(n.subject,o.subject,'Без предмета') subject, bucket, coalesce(o.orders,0) orders,
                 NOT coalesce(o.complete,false) AND s.price IS NOT NULL fallback,
                 CASE WHEN o.complete THEN o.seller ELSE s.seller_price END seller,
                 CASE WHEN o.complete THEN o.buyer ELSE s.price END buyer
          FROM ordered o FULL JOIN sampled s USING(nm_id,bucket)
          LEFT JOIN nomenclature n ON n.account_id=%(shop)s AND n.nm_id=coalesce(o.nm_id,s.nm_id)
        ) resolved GROUP BY subject,bucket ORDER BY bucket DESC, subject""",
        dict(unit=unit, shop=shop, start=start, end=end+timedelta(days=1), nms=f.get('nm_ids'))).fetchall()
    dates = [end - timedelta(days=i) for i in range((end-start).days+1)]
    periods = [f'{i:02d}:00' for i in range(24)] if hourly else [d.isoformat() for d in dates]
    cols = [{'field': 'subject', 'title': 'Предмет', 'type': 'text'}]
    if hourly:
        cols.append({'field': 'day', 'title': 'Дата, МСК', 'type': 'date'})
    cols += [{'field': 'orders', 'title': 'Заказов', 'type': 'int'},
             {'field': 'samples', 'title': 'Замеров вместо заказов', 'type': 'int'},
             {'field': 'spp', 'title': 'СПП за период, %', 'type': 'share'}]
    cols += [{'field': f'p{i}', 'title': key if hourly else dates[i].strftime('%d.%m.%Y'), 'type': 'share'}
             for i, key in enumerate(periods)]
    groups = {}
    for d in data:
        day = str(d['day'])[:10]
        rowkey = (d['subject'], day if hourly else '')
        g = groups.setdefault(rowkey, {'subject': d['subject'], 'day': day, 'orders': 0, 'samples': 0, 'cells': {}})
        g['orders'] += int(d['orders'])
        g['samples'] += int(d['samples'])
        slot = f'{d["hour"]:02d}:00' if hourly else day
        for key in (slot, 'total'):
            v = g['cells'].setdefault(key, [0, 0, True])
            v[0] += d['seller'] or 0
            v[1] += d['buyer'] or 0
            v[2] = v[2] and bool(d['complete'])
    def ratio(v):
        return float(1 - v[1]/v[0]) if v and v[2] and v[0] > 0 else None
    rows = [{**{k:v for k,v in g.items() if k != 'cells'}, 'spp': ratio(g['cells']['total']),
             **{f'p{i}': ratio(g['cells'].get(key)) for i,key in enumerate(periods)}} for g in groups.values()]
    return {'columns': cols, 'rows': rows,
            'note': 'Для каждого артикула берём цены из заказов статистики WB. Если цен нет или они неполные, '
                    'берём последнюю пару цен с российской витрины за тот же день или час МСК. Каждый такой замер '
                    'учитывается один раз. СПП предмета = 1 − сумма цен покупателей / сумма цен продавцов. '
                    'Прочерк означает, что исходных данных нет. Сегодня неполный день.',
            'empty': 'Нет заказов и замеров витрины за выбранный период.'}
