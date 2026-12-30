"""Compact 30-day charts for the action board, using RNP's calculations."""
from datetime import timedelta
from . import rnp
from .config import today_msk
from .materialize import ensure_cost_ready, NotReady
from . import wb_demand

KEYS = ('orders', 'buyouts', 'price_spp', 'ads', 'profit')


def average_order_price(row, amount_field):
    """Same daily order-weighted price for the chart and action cells."""
    orders = float(row.get('orders') or 0)
    amount = row.get(amount_field)
    return round(float(amount) / orders, 2) if orders and amount is not None else None


def daily_prices(c, shop, start, end, nms=None, *, percentages=None, before_spp=None):
    """Small, optional WB projection; no current-price fallback for historical days."""
    out = {}
    for row in c.execute('''SELECT d.nm_id, d.day, (d.data->>'orders')::numeric orders,
            (d.data->>'orders_sum_spp')::numeric orders_sum_spp, (d.data->>'orders_sum')::numeric orders_sum
        FROM agg_nm_day d JOIN agg_state s ON s.account_id=d.account_id AND s.name='nm_day'
            AND d.day BETWEEN s.covered_from AND s.covered_to
        WHERE d.account_id=%s AND d.day BETWEEN %s AND %s
          AND (%s::bigint[] IS NULL OR d.nm_id=ANY(%s::bigint[]))''', (shop, start, end, nms, nms)):
        nm, day = row['nm_id'], row['day'].isoformat()
        if percentages is not None:
            gross, net = row['orders_sum'], row['orders_sum_spp']
            pct = round(float((1-net/gross)*100), 2) if row['orders'] and gross and gross>0 and net is not None else None
            percentages.setdefault(nm, {})[day] = pct
        if before_spp is not None:
            before_spp.setdefault(nm, {})[day] = average_order_price(row, 'orders_sum')
        out.setdefault(nm, {})[day] = average_order_price(row, 'orders_sum_spp')
    return out


def values(rows, days, bp, tax, covered=None, funnel=False):
    out = {k: [] for k in ((*KEYS, 'price_before_spp') if funnel else KEYS)}
    for day in days:
        if covered is not None and not (covered[0] <= day <= covered[1]):
            for k in out:
                out[k].append(None)
            continue
        s = rows.get(day) or {}
        v = rnp._vals(s, bp, tax)
        v['price_spp'] = average_order_price(s, 'orders_sum_spp')
        if funnel:
            v['price_before_spp'] = average_order_price(s, 'orders_sum')
            v['orders'] = wb_demand.number(s.get('f_orders')) if day < today_msk() else None
        for k in out:
            out[k].append(v[k])
    return out


def get(c, shop, end=None):
    ensure_cost_ready(c, shop)
    end = min(end or today_msk(), today_msk())
    days = [end - timedelta(days=29-i) for i in range(30)]
    mp = c.execute('SELECT marketplace FROM accounts WHERE id=%s', (shop,)).fetchone()['marketplace']
    tax = rnp._tax(c, shop, end)
    covered = None
    if mp == 'wb':
        state = c.execute("SELECT covered_from, covered_to FROM agg_state WHERE account_id=%s AND name='nm_day'", (shop,)).fetchone()
        if not state or not state['covered_from'] or not state['covered_to']:
            raise NotReady('Готовых данных для графиков пока нет.')
        covered = (state['covered_from'], state['covered_to'])
        bp, bp0 = rnp.buyout_pct(c, shop)
                                                                                           
        sel = ', '.join(f"(data->>'{k}')::numeric {k}" for k in rnp.F + ['f_orders'])
        raw = c.execute(f'''SELECT nm_id, day, {sel} FROM agg_nm_day
            WHERE account_id=%s AND day BETWEEN %s AND %s ORDER BY nm_id, day''', (shop, days[0], end))
        out, current, daily = {}, None, {}
        for row in raw:
            nm = row['nm_id']
            if current is not None and current != nm:
                out[current] = values(daily, days, bp.get(current, bp0), tax, covered, funnel=True)
                daily = {}
            current = nm
            daily[row['day']] = row
        if current is not None:
            out[current] = values(daily, days, bp.get(current, bp0), tax, covered, funnel=True)
    elif mp == 'ozon':
        from . import rnp_mp
        src = rnp_mp.source(c, shop, mp, days[0], end)
        out = {nm: values(rows, days, src['bp'].get(nm, src['bp0']), tax) for nm, rows in src['day'].items()}
    else:
        raise NotReady('Графики действий для этой площадки пока недоступны.')
    from .exclusions import excluded
    hidden = excluded(c, shop)
    out = {nm: v for nm, v in out.items() if nm not in hidden}
    return {'days': [d.isoformat() for d in days], 'rows': out,
            'price_label': 'Цена с СПП, ₽' if mp == 'wb' else 'Цена продавца Ozon, ₽',
            'note': 'Заказы и выкупы — шт.; реклама — фактический расход в рублях, прибыль — расчётная по формулам РНП. '
                    'Цена — средняя в заказах дня; без заказов цены нет. Сегодня — неполный день.' +
                    (' Заказы — по воронке WB за полные дни; отсутствие данных — пропуск. Цена и прибыль сохраняют финансовые источники.' if covered else
                     ' Цена Ozon указана до соинвеста: источник РНП не содержит цену покупателя.')}


def entry_series(rows, days, covered, bp, bp0, tax, today):
    """Combine the selected articles before rounding prices and marketing efficiency."""
    series = {key: [] for key in (*KEYS, 'price_before_spp', 'krrr')}
    by_day = {}
    for row in rows:
        day = row['day']
        item = by_day.setdefault(day, {'sums': {}, 'profit': 0., 'orders': 0., 'has_orders': True,
                                       'has_finance': False, 'has_price': True, 'has_price_before_spp': True})
        qty = wb_demand.number(row.get('f_orders'))
        if qty is None:
            item['has_orders'] = False
        else:
            item['orders'] += qty
        if row.get('nm_id') is None or 'orders' not in row:
            continue
        item['has_finance'] = True
        if row.get('orders') and row.get('orders_sum_spp') is None:
            item['has_price'] = False
        if row.get('orders') and row.get('orders_sum') is None:
            item['has_price_before_spp'] = False
        rnp._add(item['sums'], {key: row.get(key) for key in rnp.F})
        item['profit'] += rnp.profit(row, bp.get(row['nm_id'], bp0), tax)
    for day in days:
        item = by_day.get(day)
        values = {}
        if item:
            if day < today and item['has_orders']:
                values['orders'] = item['orders']
            if covered[0] <= day <= covered[1] and item['has_finance']:
                sums = item['sums']
                v = rnp._vals(sums, 1., tax, item['profit'])
                values.update({key: v[key] for key in ('buyouts', 'ads', 'profit', 'krrr')})
                values['price_spp'] = average_order_price(sums, 'orders_sum_spp') if item['has_price'] else None
                if item['has_price_before_spp']:
                    values['price_before_spp'] = average_order_price(sums, 'orders_sum')
        for key in series:
            series[key].append(values.get(key))
    return {'days': [d.isoformat() for d in days], 'series': series}


def entry_dashboard(c, shop, end, nms):
    from uuid import uuid4
    from .exclusions import excluded
    from .sheets.funnel_orders import report_rows
    ensure_cost_ready(c, shop)
    today = today_msk()
    end = min(end or today - timedelta(days=1), today)
    days = [end - timedelta(days=i) for i in reversed(range(30))]
    state = c.execute("SELECT covered_from,covered_to FROM agg_state WHERE account_id=%s AND name='nm_day'", (shop,)).fetchone()
    if not state or not state['covered_from'] or not state['covered_to']:
        raise NotReady('Готовых данных для графиков пока нет.')
    bp, bp0 = rnp.buyout_pct(c, shop)
    tax = rnp._tax(c, shop, end)
    hidden = excluded(c, shop)
    fields = ', '.join(f"(data->>'{key}')::numeric {key}" for key in [*rnp.F, 'f_orders'])
    with c.transaction(), c.cursor(name='entry_charts_' + uuid4().hex) as cur:
        cur.itersize = 256
        cur.execute(f"""SELECT nm_id,day,{fields} FROM agg_nm_day WHERE account_id=%s
                     AND day BETWEEN %s AND %s AND (%s::bigint[] IS NULL OR nm_id=ANY(%s::bigint[]))
                     ORDER BY day,nm_id""", (shop, days[0], end, nms, nms))
        rows = report_rows(c, shop, days[0], end, nms, (r for r in cur if r['nm_id'] not in hidden))
        return entry_series(rows, days, (state['covered_from'], state['covered_to']), bp, bp0, tax, today)
