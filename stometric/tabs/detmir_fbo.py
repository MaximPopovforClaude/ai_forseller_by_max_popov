"""Оценка спроса FBO по соседним полным трёхчасовым замерам."""
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .detmir import table
from ..detmir_wb_packages import WB_SNAPSHOTS, package_args
from ..detmir_price_sources import PRICE_HISTORY, price_args

NOTE = ("Оценка по снижению остатка FBO между соседними замерами. Резерв или списание тоже могут уменьшить запас, "
        "а поступление внутри интервала может скрыть заказы. День указан по концу интервала, МСК. "
        "В полном дне 8 интервалов. Пропущенные интервалы в оценку не входят. "
        "Рубли считаются по цене со скидкой. Убыль от введённого начального остатка до первого замера через два дня "
        "относится к дню между ними. Для этого дня при отсутствии своей цены или себестоимости берём значение "
        "на дату первого замера. Прочерк означает, что исходных данных нет.")

                                                                                                                   
INTERVALS = "WITH "+PRICE_HISTORY+""", bounds AS (
    SELECT %(start)s::date::timestamp AT TIME ZONE 'Europe/Moscow' lo,
           (%(end)s::date+1)::timestamp AT TIME ZONE 'Europe/Moscow' hi
), points AS (
    SELECT p.*,coalesce(h.price,p.discounted_price) sale_price, h.price AS dated_price
    FROM dm_fbo_points p LEFT JOIN LATERAL (
        SELECT valid_from,price FROM price_history WHERE product_id=p.product_id
        AND variant=p.variant AND valid_from<=(p.slot AT TIME ZONE 'Europe/Moscow')::date ORDER BY valid_from DESC,priority DESC LIMIT 1
    ) h ON true,bounds
    WHERE p.account_id=%(shop)s AND p.slot>=lo-interval '3 hours' AND p.slot<hi
      AND (%(ids)s::bigint[] IS NULL OR product_id=ANY(%(ids)s))
), paired AS (
    SELECT coalesce(n.slot,p.slot+interval '3 hours') slot, coalesce(n.product_id,p.product_id) product_id,
        coalesce(n.variant,p.variant) variant, coalesce(n.sku,p.sku) sku,
        coalesce(n.product_code,p.product_code) product_code, coalesce(n.title,p.title) title,
        p.stock old_stock,n.stock stock,p.sale_price old_price,n.sale_price price,n.dated_price
    FROM points n FULL JOIN points p ON n.slot=p.slot+interval '3 hours' AND
         (n.product_id,n.variant)=(p.product_id,p.variant)
), movements AS (
    SELECT v.*, s.observed_at, (v.slot AT TIME ZONE 'Europe/Moscow')::date AS day,
        CASE WHEN stock>=0 AND old_stock>=0 THEN greatest(old_stock-stock,0) END qty,
        CASE WHEN stock>=0 AND old_stock>=0 THEN greatest(stock-old_stock,0) END replenished
    FROM paired v JOIN dm_fbo_samples s ON s.account_id=%(shop)s AND s.slot=v.slot,bounds
    WHERE v.slot>=lo AND v.slot<hi
), amounts AS (
    SELECT m.*, CASE WHEN qty=0 THEN 0 WHEN dated_price IS NOT NULL OR (price=old_price AND price>0) THEN qty*price END amount
    FROM movements m
)
"""
UNIT_DAYS = """
, opening AS (
    SELECT o.*,coalesce(h.price,cat.discounted_price,first_file.price,o.price) AS effective_price
    FROM dm_opening_fbo_sales o
    LEFT JOIN LATERAL (SELECT price FROM price_history p
        WHERE (p.product_id,p.variant)=(o.product_id,o.variant) AND p.valid_from<=o.day
        ORDER BY valid_from DESC,priority DESC LIMIT 1) h ON true
    LEFT JOIN dm_product_details cat ON (cat.account_id,cat.product_id,cat.variant,cat.day)=(o.account_id,o.product_id,o.variant,o.day)
    LEFT JOIN LATERAL (SELECT price FROM price_history p
        WHERE (p.product_id,p.variant,p.valid_from)=(o.product_id,o.variant,o.day+1)
        ORDER BY priority DESC LIMIT 1) first_file ON true
    WHERE o.account_id=%(shop)s
      AND o.day BETWEEN %(start)s::date-1 AND %(end)s AND o.day<(now() AT TIME ZONE 'Europe/Moscow')::date
      AND (%(ids)s::bigint[] IS NULL OR o.product_id=ANY(%(ids)s))
), regular_amounts AS (
    SELECT m.*,o.closing_slot IS NOT NULL AS assigned_to_previous_day FROM amounts m
    LEFT JOIN opening o ON (o.product_id,o.variant,o.closing_slot)=(m.product_id,m.variant,m.slot)
    WHERE NOT EXISTS (SELECT FROM opening x WHERE (x.product_id,x.variant,x.day)=(m.product_id,m.variant,m.day))
), unit_days AS (
    SELECT day,product_id,variant,max(product_code) product_code,max(sku) sku,max(title) title,
        sum(CASE WHEN assigned_to_previous_day AND qty IS NOT NULL THEN 0 ELSE qty END) qty,
        sum(CASE WHEN assigned_to_previous_day AND replenished IS NOT NULL THEN 0 ELSE replenished END) replenished,
        CASE WHEN count(*) FILTER(WHERE qty IS NOT NULL AND amount IS NULL AND NOT assigned_to_previous_day)=0
             THEN sum(CASE WHEN assigned_to_previous_day AND qty IS NOT NULL THEN 0 ELSE amount END) END amount,
        sum(CASE WHEN assigned_to_previous_day THEN 0 ELSE amount END) AS known_amount,
        sum(qty) FILTER(WHERE amount IS NOT NULL AND NOT assigned_to_previous_day) AS priced_qty,
        bit_or(1 << (extract(hour FROM slot AT TIME ZONE 'Europe/Moscow')::int/3)) FILTER(WHERE qty IS NOT NULL) mask,
        count(*) FILTER(WHERE qty IS NULL) unknown, false AS opening_basis
    FROM regular_amounts GROUP BY day,product_id,variant
    UNION ALL
    SELECT day,product_id,variant,coalesce(product_code,article),sku,title,qty,replenished,
        CASE WHEN qty=0 THEN 0 WHEN effective_price>0 THEN qty*effective_price END,
        CASE WHEN effective_price>0 THEN qty*effective_price END,
        CASE WHEN effective_price>0 THEN qty END,NULL::int,
        CASE WHEN closing_qty IS NULL THEN 1 ELSE 0 END,true
    FROM opening WHERE day >= %(start)s
)
"""
DAILY_COSTS = ", "+WB_SNAPSHOTS+"""
, charges AS (
    SELECT * FROM dm_daily_charges WHERE account_id=%(shop)s AND day BETWEEN %(start)s AND %(end)s AND
        (%(ids)s::bigint[] IS NULL OR product_id=ANY(%(ids)s))
), fee_days AS (
    SELECT day,product_id,variant,a.product_code,a.sku,a.title,a.qty,a.replenished,a.amount,a.known_amount,a.priced_qty,a.known_amount*k.commission AS known_agency,a.mask,
        a.qty>0 AND a.amount IS NULL AS lacks_price,
        a.qty>0 AND k.commission IS NULL AS lacks_category,
        a.qty>0 AND (k.kg IS NULL OR k.litres IS NULL) AS lacks_package,
        a.qty>0 AND k.cost IS NULL AS lacks_cost,a.unknown,a.opening_basis,
        CASE WHEN a.qty=0 THEN 0 ELSE a.qty*k.cost END goods_cost,
        CASE WHEN a.qty=0 THEN 0 ELSE a.amount-a.qty*(k.cost+k.legacy_expenses) END legacy_profit,
        CASE WHEN a.qty=0 THEN 0 ELSE a.amount*k.commission END agency,
        CASE WHEN a.qty=0 THEN 0 ELSE a.qty*k.processing END handling,
        CASE WHEN a.qty=0 THEN 0 ELSE a.qty*k.delivery END logistics,
        CASE WHEN d.returns=0 THEN 0 ELSE d.returns*k.return_fee END return_fee,
        dm_storage_charge(%(shop)s,k.version,k.path,k.item_group,day,k.litres,d.warehouses) storage,
        d.return_reversal,d.tax,d.other,0::numeric ads
    FROM unit_days a FULL JOIN charges d USING(day,product_id,variant)
    LEFT JOIN wb_packages wb ON day BETWEEN wb.first_day AND wb.last_day
    CROSS JOIN LATERAL dm_unit_economy(%(shop)s,product_id,variant,day,CASE WHEN a.opening_basis AND a.qty IS NOT NULL THEN day+1 END,wb.codes,wb.observed) k
), margins AS (
    SELECT *, amount-goods_cost before_fees,amount-goods_cost-agency-handling-logistics profit FROM fee_days
), economics AS (
    SELECT *,profit-return_fee-storage-return_reversal-other-ads operating,
        CASE WHEN (opening_basis AND qty IS NOT NULL) OR bit_count(mask::bit(8))=(CASE WHEN day=(now() AT TIME ZONE 'Europe/Moscow')::date
            THEN 1+extract(hour FROM now() AT TIME ZONE 'Europe/Moscow')::int/3 ELSE 8 END)
        THEN profit-return_fee-storage-return_reversal-tax-other-ads END net FROM margins
)
"""
MONEY = ('amount','before_fees','profit','goods_cost','agency','handling','logistics','return_fee','storage',
         'return_reversal','tax','other','ads','operating','net','legacy_profit')

PARTIAL_MONEY = {'amount':'known_amount','agency':'known_agency','handling':'handling','logistics':'logistics',
                 'goods_cost':'goods_cost','before_fees':'before_fees','profit':'profit'}

PRODUCT = [('product_id','ID товара','int'),('product_code','Код ДМ','text'),('sku','SKU','text'),
           ('title','Товар','text'),('variant','Размер (ID)','text')]
DAY = [('day','День, МСК','date')]
QTY = [('qty','Заказано, оценка, шт.','int')]
AMOUNT = [('amount','Заказано, оценка, ₽','money')]
PROFIT = [('before_fees','До расходов площадки, оценка, ₽','money'),
          ('profit','Маржа заказа после комиссии и логистики, ₽','money')]
COVERAGE = [('intervals','Интервалов с данными','int'),('expected','Интервалов по расписанию','int'),('unknown','Пропуски замеров','int'),
            ('opening_items','Позиций по начальному остатку','int'),('opening_missing','Из них без первого замера','int')]


def params(shop,f):
    return dict(shop=shop,start=f['date_from'],end=f['date_to'],ids=f.get('nm_ids'))


def report(c,shop,f,group,metrics):
    dims={'product':'product_id,variant','day':'day','product_day':'day,product_id,variant',
          'article_day':'day,product_id'}[group]
    identity=',max(product_code) product_code,max(sku) sku,max(title) title' if group!='day' else ''
                                                                           
    per_day_dims=dims if 'day' in dims.split(',') else 'day,'+dims
                                                                            
                                                                          
                                                                              
    order_fields = {'amount','goods_cost','before_fees','agency','handling','logistics','profit','legacy_profit'}
    def aggregate(*, period=False):
        columns=[]
        for col in MONEY:
            if col in order_fields:
                required = 'qty IS NOT NULL OR opening_missing>0' if period else 'qty IS NOT NULL OR opening_basis'
                columns.append(f'CASE WHEN NOT bool_or(({required}) AND {col} IS NULL) THEN sum({col}) END {col}')
            else:
                columns.append(f'CASE WHEN count({col})=count(*) THEN sum({col}) END {col}')
        return ','.join(columns)
                                                                                     
    known_day=','.join(f'sum({source}) AS part_{key}' for key,source in PARTIAL_MONEY.items())
    known_period=','.join(f'sum(part_{key}) AS part_{key}' for key in PARTIAL_MONEY)
    gaps={'lacks_price':'цена со скидкой','lacks_category':'тарифная категория',
          'lacks_package':'вес или объём упаковки','lacks_cost':'себестоимость'}
    gap_flags=','.join(f'bool_or({key}) AS {key}' for key in gaps)
    per_day=(f'SELECT {per_day_dims}{identity},sum(qty) qty,sum(replenished) replenished,'
             'coalesce(bit_count(bit_or(mask)::bit(8)),0) intervals,sum(unknown) unknown,'
             'count(*) FILTER(WHERE opening_basis) opening_items,count(*) FILTER(WHERE opening_basis AND qty IS NULL) opening_missing,'
             +aggregate()+','+known_day+','+gap_flags+',sum(priced_qty) priced_qty'+
             f' FROM economics GROUP BY {per_day_dims}')
    agg=(f'SELECT {dims}{identity},CASE WHEN sum(opening_missing)=0 THEN sum(qty) END qty,'
         'CASE WHEN sum(opening_missing)=0 THEN sum(replenished) END replenished,sum(intervals) intervals,'
         'sum(unknown) unknown,sum(opening_items) opening_items,sum(opening_missing) opening_missing,'
         +aggregate(period=True)+','+known_period+','+gap_flags+',sum(priced_qty) priced_qty'+f' FROM grouped GROUP BY {dims}')
    query=INTERVALS+UNIT_DAYS+DAILY_COSTS+', grouped AS ('+per_day+') '
    if group=='day':
        query+=', daily AS ('+agg+') SELECT d::date AS day,v.qty,v.replenished,'+','.join('v.'+k for k in (*MONEY, *(f'part_{f}' for f in PARTIAL_MONEY), 'priced_qty', *gaps))+""",
            coalesce(v.intervals,0) intervals,v.unknown,v.opening_items,v.opening_missing FROM generate_series(%(start)s::date::timestamp,
            least(%(end)s::date,(now() AT TIME ZONE 'Europe/Moscow')::date)::timestamp,interval '1 day') d
            LEFT JOIN daily v ON v.day=d::date ORDER BY day DESC"""
    else:
        query+=agg+(' ORDER BY day DESC,title,product_id' if group in ('product_day','article_day')
                    else ' ORDER BY qty DESC NULLS LAST,title,product_id,variant')
    rows=c.execute(query,package_args(c,price_args(c,params(shop,f)))).fetchall()
    extras=[]
    for key,label,fmt in metrics:
        if key in PARTIAL_MONEY:
            incomplete=any(r[key] is None for r in rows)
            known=any(r['part_'+key] is not None and (r['qty'] or r['priced_qty']) for r in rows)
            if incomplete and known:
                extras.append(('part_'+key,label+' · известная часть',fmt))
    if any(k=='part_amount' for k,_,_ in extras):
        extras.append(('priced_qty','Заказы с известной ценой, шт.','int'))
    fields=(DAY if 'day' in group else [])+(PRODUCT if 'product' in group else [])+metrics+extras+COVERAGE
    now=datetime.now(ZoneInfo('Europe/Moscow'))
    def scheduled(start,end):
        days=max(0,(min(end,now.date())-start).days+1)
        return days*8-(7-now.hour//3 if days and end>=now.date() else 0)
    for row in rows:
        day=row.get('day')
        row['expected']=scheduled(day,day) if day else scheduled(f['date_from'],f['date_to'])
    if any(field in MONEY for field,_,_ in metrics):
        for row in rows:
            row['missing_inputs']=', '.join(label for key,label in gaps.items() if row[key])
        if group=='product' and any(r['missing_inputs'] for r in rows):
            fields.append(('missing_inputs','Чего не хватает для расчёта','text'))
    result=table(c,shop,'dm_catalog',fields,rows)
    result['note'] += ' '+NOTE
    if any(field in MONEY for field,_,_ in metrics):
        missing=[label for key,label in gaps.items() if any(r[key] for r in rows)]
        if missing:
            result['note']+=' Для части заказов нужны данные — '+', '.join(missing)+'. Подробности по товарам — в «Онлайн цене».'
    if group!='product':
        return result
    total={'title':'Итого по доступным замерам'}
    for key,_,_ in metrics:
        required = ([r for r in rows if r['qty'] is not None or r['opening_missing']]
                    if key in order_fields or key in ('qty','replenished') else rows)
        available=[r[key] for r in required if r[key] is not None]
        if available and len(available)==len(required):
            total[key]=sum(available)
    for key,_,_ in extras:
        values=[r[key] for r in rows if r[key] is not None]
        if values:
            total[key]=sum(values)
    result['total_row']=total
    return result


def quantities(c,a):
    return c.execute(INTERVALS+UNIT_DAYS+"""SELECT day,product_id,variant,
      CASE WHEN opening_basis OR bit_count(mask::bit(8))=(CASE WHEN day=(now() AT TIME ZONE 'Europe/Moscow')::date
         THEN 1+extract(hour FROM now() AT TIME ZONE 'Europe/Moscow')::int/3 ELSE 8 END) OR qty>0 THEN qty END qty
      FROM unit_days""",price_args(c,a)).fetchall()


def units(c,shop,f):
    return report(c,shop,f,'product',QTY)

def rubles(c,shop,f):
    return report(c,shop,f,'product',AMOUNT)

def profit(c,shop,f):
    result=report(c,shop,f,'product',QTY+AMOUNT+PROFIT+FEES)
    result['note']+=' Чистая прибыль требует сверки возвратов, хранения, налога и прочих расходов за день.'
    return result

FEES = [('goods_cost','Себестоимость заказов, ₽','money'),('agency','Комиссия ДМ, ₽','money'),
        ('handling','Обработка, ₽','money'),('logistics','Доставка, ₽','money'),
        ('return_fee','Обработка возвратов, ₽','money'),('return_reversal','Возвращённая маржа, ₽','money'),
        ('storage','Хранение на РЦ, ₽','money'),('ads','Реклама, ₽','money'),
        ('other','Прочие расходы, ₽','money'),('operating','Оперативная прибыль до налога, оценка, ₽','money'),('tax','Налог, ₽','money'),('net','Чистая прибыль, оценка, ₽','money'),
        ('legacy_profit','По ручным расходам прежнего расчёта, до налога, ₽','money')]

DAILY = [
    ('qty','Заказы: количество, оценка FBO, шт.','int'),
    ('amount','Сумма заказов, оценка FBO, ₽','money'),
    ('before_fees','Прибыль до расходов площадки, оценка, ₽','money'),
    ('profit','Маржа заказов после комиссии, обработки и доставки, ₽','money'),
    *FEES,
    ('replenished','Прирост остатка FBO, шт.','int'),
]
MONTHS = 'янв фев мар апр май июн июл авг сен окт ноя дек'.split()
WEEKDAYS = 'пн вт ср чт пт сб вс'.split()


def _day_sheet(c, shop, f, *, by_article):
    result = report(c, shop, f, 'day', DAILY)
    daily = result['rows']
    columns = [{'field':'label', 'title':'Показатели по дням · FBO', 'type':'label'}]
    rows = {key: {'row':key, 'label':title, 'fmt':fmt} for key,title,fmt in DAILY+COVERAGE}
                                                                                                    
    for field in PARTIAL_MONEY:
        if any(r[field] is None and (r['opening_items'] or r['intervals']) for r in daily) and any(r['part_'+field] is not None and (r['qty'] or r['priced_qty']) for r in daily):
            key='part_'+field
            rows[key]=dict(row=key,label=rows[field]['label']+' · известная часть',fmt='money')
            if field=='amount':
                rows['priced_qty']=dict(row='priced_qty',label='Заказы с известной ценой, шт.',fmt='int')
    months = defaultdict(list)
    for record in daily:
        day = record['day']
        month = day.strftime('%Y-%m')
        if not by_article and month not in months:
            columns.append({'field':month, 'title':f'{MONTHS[day.month-1]}. {day.year}', 'type':'rowfmt'})
        months[month].append(record)
        title = day.strftime('%d.%m') + (' ' + WEEKDAYS[day.weekday()] if by_article else '')
        columns.append({'field':day.isoformat(), 'title':title, 'type':'rowfmt'})
        for key,row in rows.items():
            row[day.isoformat()] = record[key]
    if not by_article:
        for month, records in months.items():
            for key,row in rows.items():
                known = [r[key] for r in records if r[key] is not None]
                missing = (key=='net' and len(known)!=len(records)) or key in MONEY and any(
                    (r['intervals'] or r['opening_items']) and r[key] is None for r in records)
                if key in ('qty','replenished'):
                    missing = any(r['opening_missing'] for r in records)
                row[month] = sum(known) if known and not missing else None
                                                                                   
    display_keys = []
    for key in rows:
        if key.startswith('part_') or key=='priced_qty':
            continue
        display_keys.append(key)
        if 'part_'+key in rows:
            display_keys.append('part_'+key)
            if key=='amount':
                display_keys.append('priced_qty')
    display_rows = [rows[key] for key in display_keys]
    if by_article:
        sections = {'qty':'Заказы и прибыль по заказам FBO', 'replenished':'Остатки и замеры'}
        display_rows = []
        for key in display_keys:
            row=rows[key]
            if key in sections:
                display_rows.append({'label':sections[key], 'fmt':'h'})
            display_rows.append(row)
    result.update(columns=columns, rows=display_rows, layout='sheet')
    result['note'] += (' 30 дней по выбранным артикулам. Сегодняшний день неполный.' if by_article else
                       ' Итог месяца учитывает доступные замеры за выбранные даты.')
    return result


def dashboard(c,shop,f):
    return _day_sheet(c, shop, f, by_article=False)


def sku_dashboard(c,shop,f):
    if not f.get('nm_ids'):
        return {'columns':[], 'rows':[], 'plain':True,
                'empty':'Выберите один или несколько артикулов Детского мира вверху страницы.'}
    end = min(f['date_to'], datetime.now(ZoneInfo('Europe/Moscow')).date())
    return _day_sheet(c, shop, {**f, 'date_from':end-timedelta(days=29), 'date_to':end}, by_article=True)


def actions(c, shop, f):
    from ..manager import KINDS

    end = min(f['date_to'], datetime.now(ZoneInfo('Europe/Moscow')).date())
    days = [end-timedelta(days=i) for i in range((end-f['date_from']).days+1)]
    chart_days = [end-timedelta(days=i) for i in reversed(range(30))]
    window = {**f, 'date_from':min(f['date_from'], chart_days[0]), 'date_to':end}
    result = report(c, shop, window, 'article_day', DAILY)
    articles = {}

    def product(pid, title, code):
        if pid not in articles:
            articles[pid] = dict(product_id=pid, title=title, product_code=code, sku=None, fbo=None, fbs=None, days={}, events={})
        return articles[pid]

    args = params(shop, {**f, 'date_to':end})
    catalog = c.execute("""SELECT product_id,max(title) title,
        string_agg(DISTINCT coalesce(product_code,sku), ', ' ORDER BY coalesce(product_code,sku)) code,
        string_agg(DISTINCT sku, ', ' ORDER BY sku) sku,
        CASE WHEN count(fbo)=count(*) THEN sum(fbo) END fbo,
        CASE WHEN count(fbs)=count(*) THEN sum(fbs) END fbs FROM dm_products
        WHERE account_id=%(shop)s AND day=(SELECT max(day) FROM dm_snapshots
            WHERE account_id=%(shop)s AND day<=%(end)s)
        AND (%(ids)s::bigint[] IS NULL OR product_id=ANY(%(ids)s))
        GROUP BY product_id ORDER BY max(title),product_id""", args).fetchall()
    for r in catalog:
        product(r['product_id'], r['title'], r['code']).update(fbo=r['fbo'], fbs=r['fbs'], sku=r['sku'])
    for r in result['rows']:
        item = product(r['product_id'], r['title'], r['product_code'] or r['sku'])
        if item['sku'] is None:
            item['sku'] = r['sku']
        item['days'][str(r['day'])] = {key:r[key] for key in ('qty','amount','profit','operating','intervals','expected','unknown','opening_items','opening_missing')}

    changes = c.execute(INTERVALS+"""SELECT m.product_id,m.title,coalesce(m.product_code,m.sku) code,
        m.day,m.variant,m.slot,m.observed_at,change.kind,change.prev,change.curr
        FROM movements m CROSS JOIN LATERAL (VALUES
            ('stock',m.old_stock,m.stock),('price',m.old_price,m.price)
        ) change(kind,prev,curr) WHERE change.prev<>change.curr
        ORDER BY m.slot DESC,m.product_id,m.variant,change.kind""", price_args(c,args)).fetchall()
    for r in changes:
        stock = r['kind']=='stock'
        label = 'Остаток FBO' if stock else 'Цена'
        if r['variant']:
            label += ' · '+r['variant']
        event = dict(id=f"{r['slot']}:{r['kind']}:{r['variant']}", kind='auto:'+r['kind'], auto=True,
                     value=f"{label}: {r['prev']} → {r['curr']} {'шт.' if stock else '₽'}",
                     detected_at=r['observed_at'])
        product(r['product_id'], r['title'], r['code'])['events'].setdefault(str(r['day']), []).append(event)

    manual = c.execute("""SELECT a.id,a.nm_id,a.day,a.created_at,a.kind,a.value,a.note,a.user_id,p.title,p.code
        FROM nm_actions a LEFT JOIN LATERAL (SELECT title,coalesce(product_code,sku) code FROM dm_products
            WHERE account_id=a.account_id AND product_id=a.nm_id AND day<=%(end)s
            ORDER BY day DESC,variant LIMIT 1) p ON true
        WHERE a.account_id=%(shop)s AND a.day BETWEEN %(start)s AND %(end)s AND
              (%(ids)s::bigint[] IS NULL OR a.nm_id=ANY(%(ids)s))
        ORDER BY a.created_at DESC,a.id DESC""", args).fetchall()
    for r in manual:
        event = {key:r[key] for key in ('id','created_at','kind','value','note','user_id')}
        product(r['nm_id'], r['title'], r['code'])['events'].setdefault(str(r['day']), []).append(event)

    columns = [('product_code','Артикул','text'),('product_id','ID товара','int'),('title','Товар','text'),('sku','SKU','text'),
               ('fbo','Остаток FBO, шт.','int'),('fbs','Остаток FBS, шт.','int'),('label','Показатель','text')]
    result.update(custom='detmir_board', rows=list(articles.values()),
                  columns=[{'field':key,'title':title,'type':fmt} for key,title,fmt in columns] +
                          [{'field':str(d),'title':f'{d:%d.%m} {WEEKDAYS[d.weekday()]}','type':'rowfmt'} for d in days],
                  board_days=[str(d) for d in days], chart_days=[str(d) for d in chart_days],
                  kinds=[k for k in KINDS if k['key']!='superboost'])
    return result


def board_export(board):
    """Expand each product into numeric series and a dated action log for Excel and Google Sheets."""
    names = {kind['key']:kind['title'] for kind in board['kinds']}
    rows = []
    for item in board['rows']:
        identity = {k:item[k] for k in ('product_code','product_id','title','sku','fbo','fbs')}
        metrics = [DAILY[0], DAILY[1], DAILY[3], *COVERAGE]
        for key,title,fmt in metrics:
            rows.append({**identity, 'label':title, 'fmt':fmt,
                         **{d:item['days'].get(d,{}).get(key) for d in board['board_days']}})
        log = {**identity, 'label':'Действия'}
        for day,events in item['events'].items():
            lines = []
            for e in events:
                ts = e.get('detected_at') or e['created_at']
                stamp = datetime.fromisoformat(str(ts)).astimezone(ZoneInfo('Europe/Moscow')).strftime('%d.%m %H:%M')
                label = '' if e.get('auto') else names.get(e['kind'],e['kind'].removeprefix('custom:'))
                lines.append(' · '.join(v for v in (stamp+' МСК',label,e.get('value'),e.get('note')) if v))
            log[day] = '\n'.join(lines)
        rows.append(log)
    return {**board, 'rows':rows}
