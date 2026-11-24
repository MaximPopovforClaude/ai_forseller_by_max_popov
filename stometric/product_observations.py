"""Product events from comparable, completed marketplace observations."""
from datetime import datetime, timezone
import json

STOCK_SOURCES = {
    'stocks_wb': ('stocks_wb_snap', 'nm_id', 'quantity', 'FBO', 'wb'),
    'stocks_seller': ('stocks_seller_snap', 'nm_id', 'quantity', 'FBS', 'wb'),
    'oz_stocks': ('oz_stocks', 'sku', 'available', 'FBO', 'ozon'),
}
POINT_LABELS = {'on': 'включены', 'paused': 'приостановлены', 'off': 'выключены'}


def finish_stocks(c, shop, source, snap, row_count):
    table, nm, quantity, scheme, market = STOCK_SOURCES[source]
    args = dict(shop=shop, source=source, snap=snap, count=row_count, scheme=scheme, market=market)
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f'stock-history:{shop}:{source}',))
    c.execute("""INSERT INTO balance_stock_runs(account_id,source,snap_at,row_count)
        VALUES (%(shop)s,%(source)s,%(snap)s,%(count)s) ON CONFLICT DO NOTHING""", args)
                                                                                  
                                                                          
    c.execute(f"""WITH recent AS (
        SELECT snap_at FROM balance_stock_runs WHERE account_id=%(shop)s AND source=%(source)s
        ORDER BY snap_at DESC LIMIT 2
    ), totals AS (
        SELECT {nm} AS nm, snap_at, sum({quantity}) AS qty FROM {table}
        WHERE account_id=%(shop)s AND snap_at IN (SELECT snap_at FROM recent)
        GROUP BY {nm},snap_at HAVING count(*)=count({quantity}) AND min({quantity})>=0
    )
    INSERT INTO card_changes(account_id,nm_id,kind,field,old_value,new_value,source,detected_at)
    SELECT %(shop)s, cur.nm,'stock_level',%(scheme)s,to_jsonb(prev.qty),to_jsonb(cur.qty),%(market)s,%(snap)s
    FROM totals cur JOIN totals prev ON prev.nm=cur.nm AND prev.snap_at<cur.snap_at
    WHERE cur.snap_at=%(snap)s AND ((prev.qty=0 AND cur.qty>0) OR
        (prev.qty>0 AND cur.qty=0) OR cur.qty-prev.qty>5) ON CONFLICT DO NOTHING""", args)


def stock_label(scheme, old, new):
    if new == 0:
        return f'{scheme}: запас закончился (было {old:g} шт.)'
    if old == 0:
        return f'{scheme}: снова в наличии, {new:g} шт.'
    return f'{scheme}: пополнение +{new-old:g} шт., остаток {new:g} шт.'


def observe_points(c, shop, states, observed_at=None):
    """Only explicit SKU-wide status. Absence and individual campaign status have no meaning here."""
    at = observed_at or datetime.now(timezone.utc)
    if not states or len(states) > 10000 or any(v not in POINT_LABELS for v in states.values()):
        raise ValueError('Нужны явные статусы баллов за отзывы по артикулам.')
    owned = {r['nm_id'] for r in c.execute('SELECT nm_id FROM nomenclature WHERE account_id=%s AND nm_id=ANY(%s)',
                                          (shop, list(states)))}
    if owned != set(states):
        raise ValueError('В списке есть артикулы из другого магазина.')
    changes = 0
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f'review-points:{shop}',))
    for nm, state in sorted(states.items()):
        row = c.execute('SELECT state,observed_at FROM review_point_states WHERE account_id=%s AND nm_id=%s', (shop,nm)).fetchone()
        if row and row['observed_at'] >= at:
            continue
        if row and row['state'] != state:
            c.execute("""INSERT INTO card_changes(account_id,nm_id,kind,field,old_value,new_value,source,detected_at)
                         VALUES(%s,%s,'review_points','participation',%s,%s,'wb',%s)""",
                      (shop,nm,json.dumps(row['state']),json.dumps(state),at))
            changes += 1
        c.execute("""INSERT INTO review_point_states VALUES(%s,%s,%s,%s) ON CONFLICT(account_id,nm_id)
                     DO UPDATE SET state=excluded.state,observed_at=excluded.observed_at""",(shop,nm,state,at))
    return changes


POINT_WORDS = {'включены':'on', 'выключены':'off', 'приостановлены':'paused',
               'активны':'on', 'не активны':'off', 'неактивны':'off'}


def point_rows(rows):
    """Explicit product-level status column. Reject a campaign-specific table."""
    columns = None
    states = {}
    for number, values in enumerate(rows, 1):
        if number > 10050:
            raise ValueError('В файле больше 10 000 товаров.')
        cells = [str(x or '').strip().lower() for x in values]
        if columns is None:
            if 'артикул wb' not in cells and 'артикул wildberries' not in cells:
                continue
            if 'баллы за отзывы' not in cells or any('кампани' in x or 'акци' in x for x in cells):
                continue
            columns = (next(i for i,x in enumerate(cells) if x in ('артикул wb','артикул wildberries')),
                       cells.index('баллы за отзывы'))
            continue
        if not any(cells):
            continue
        if max(columns) >= len(cells):
            raise ValueError(f'В строке {number} отсутствует статус или артикул.')
        sku, word = (cells[i] for i in columns)
        if not sku.isdecimal() or not 0 < int(sku) < 2**63 or word not in POINT_WORDS:
            raise ValueError(f'В строке {number} нужен артикул WB и явный статус баллов.')
        state = POINT_WORDS[word]
        if states.setdefault(int(sku), state) != state:
            raise ValueError(f'Два статуса артикула в строке {number}.')
    if not states:
        raise ValueError('Нужны столбцы «Артикул WB» и «Баллы за отзывы» с итоговым статусом товара.')
    return states
