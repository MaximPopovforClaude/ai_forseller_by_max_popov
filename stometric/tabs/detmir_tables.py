"""Дневные матрицы и единая экономика товара Детского мира."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from .detmir import CATALOG, table
from ..detmir_price_sources import DISCOUNT_PCT, PRICE_HISTORY, price_args
from ..detmir_wb_packages import WB_SNAPSHOTS, package_args


def args(shop,f):
    today = datetime.now(ZoneInfo('Europe/Moscow')).date()
    return dict(shop=shop,start=f['date_from'],end=min(f['date_to'],today),ids=f.get('nm_ids'))

def matrix(c,shop,f,kind):
    from .detmir_fbo import quantities
    a=args(shop,f)
    catalog=c.execute('SELECT product_id,variant,article,product_code,sku,title FROM ('+
                      CATALOG+') p ORDER BY coalesce(article,product_code,sku),product_id,variant',a).fetchall()
    opening = []
    if kind in ('fbo','orders'):
        opening = c.execute("""SELECT product_id,variant,opening_day AS day,article,opening_qty AS qty,
                   qty AS decrease FROM dm_opening_fbo_sales
            WHERE account_id=%(shop)s AND opening_day BETWEEN %(start)s::date-1 AND %(end)s
              AND (%(ids)s::bigint[] IS NULL OR product_id=ANY(%(ids)s))
            ORDER BY opening_day,product_id,variant""",a).fetchall()
    opening_articles = {(r['product_id'],r['variant']):r['article'] for r in opening}
                                                                                                       
    identities={}
    rows={}
    for product in catalog:
        pid=product['product_id']
        article=product['article'] or opening_articles.get((pid,product['variant'])) or product['product_code'] or product['sku'] or str(pid)
        key=(pid,article)
        identities[pid,product['variant']]=key
        rows.setdefault(key,dict(product_id=pid,article=article,title=product['title']))
    if kind=='orders':
        data=quantities(c,a)
    else:
        field={'fbo':'fbo','fbs':'fbs'}[kind]
        data=c.execute(f"""SELECT product_id,variant,day,{field} qty FROM dm_products WHERE account_id=%(shop)s
            AND day BETWEEN %(start)s AND %(end)s AND (%(ids)s::bigint[] IS NULL OR product_id=ANY(%(ids)s))""",a).fetchall()
    for pair, article in opening_articles.items():
        key = identities.setdefault(pair,(pair[0],article))
        rows.setdefault(key,dict(product_id=pair[0],article=article,title=None))
    entered = {(r['product_id'],r['variant'],r['day']) for r in opening}
    if kind == 'fbo' and opening:
        data = [r for r in data if (r['product_id'],r['variant'],r['day']) not in entered]
        data.extend(r for r in opening if r['day'] >= a['start'])
    sums={}
    for r in data:
        pid=r['product_id']
        key=identities.get((pid,r['variant']),(pid,str(pid)))
        rows.setdefault(key,dict(product_id=pid,article=key[1],title=None))
        cell=(key,str(r['day']))
        amount=sums.get(cell,0)
        sums[cell]=amount+r['qty'] if amount is not None and r['qty'] is not None else None
    for (key,day),qty in sums.items():
        rows[key][day]=qty
    dates=[a['end']-timedelta(days=i) for i in range((a['end']-a['start']).days+1)]
    fields=[('article','Артикул','text'),('title','Товар','text'),('product_id','ID ДМ','int')]
    comparison_days=set()
    for r in opening:
        day = r['day']+timedelta(days=1)
        if day > a['end']:
            continue
        comparison_days.add(day)
        row = rows[identities[r['product_id'],r['variant']]]
        field = 'opening_drop_'+str(day)
        partial = row.get(field,0)
        row[field] = partial + r['decrease'] if partial is not None and r['decrease'] is not None else None
    opening_days = {r['day'] for r in opening} if kind=='fbo' else set()
    for day in dates:
        title=day.strftime('%d.%m.%y')
        fields.append((str(day),title+(' · есть ввод' if day in opening_days else ''),'int'))
        if day in comparison_days:
            fields.append(('opening_drop_'+str(day),'Убыло за '+title+' по вводу FBO, шт.','int'))
    result=table(c,shop,'dm_catalog',fields,list(rows.values()))
    result['plain']=True
    result['note'] += (' Оценка FBO по снижению запасов. При пропусках показан известный минимум заказов. Ноль означает, что все ожидаемые интервалы проверены.'
                       if kind=='orders' else ' Последний полный каталог за день, шт. Прочерк — нет замера для товара.')
    if opening:
        result['note'] += (' Введённый остаток относится к концу указанного дня. Убыль за следующие сутки считается до первого'
                           ' сохранённого остатка после этих суток. Та же убыль входит в оценку заказов и прибыли.')
    return result

def stock_fbo(c,shop,f):
    return matrix(c,shop,f,'fbo')

def stock_fbs(c,shop,f):
    return matrix(c,shop,f,'fbs')

def orders(c,shop,f):
    return matrix(c,shop,f,'orders')

def economics(c,shop,f,online=False):
    a=args(shop,f)
    data=c.execute("WITH "+PRICE_HISTORY+", "+WB_SNAPSHOTS+""" SELECT p.product_id,p.variant,coalesce(p.article,p.product_code,p.sku) article,
        p.sku,p.barcodes,p.title,coalesce(h.base_price,p.base_price) base_price,"""+DISCOUNT_PCT+""" discount_pct,coalesce(h.price,p.discounted_price) price,h.valid_from price_since,
        k.*,costs.valid_from cost_since,
        (SELECT jsonb_object_agg(r.warehouse,r.turnover_period) FROM dm_storage_rates r JOIN dm_tariffs t
         ON (t.scope_id,t.version,t.category)=(r.scope_id,r.version,r.category) JOIN dm_tariff_for(p.account_id,k.version) v ON (t.scope_id,t.version)=(v.scope_id,v.version) WHERE (t.version,t.path)=(k.version,k.path)) storage_periods FROM ("""+CATALOG+""") p
        LEFT JOIN LATERAL (SELECT valid_from,price,base_price,discount_pct FROM price_history WHERE product_id=p.product_id AND variant=p.variant AND valid_from<=%(end)s ORDER BY valid_from DESC,priority DESC LIMIT 1) h ON true
        LEFT JOIN wb_packages wb ON %(end)s BETWEEN wb.first_day AND wb.last_day
        CROSS JOIN LATERAL dm_unit_economy(p.account_id,p.product_id,p.variant,%(end)s,p.opening_observation,wb.codes,wb.observed) k
        LEFT JOIN LATERAL (SELECT valid_from FROM dm_fbo_costs WHERE account_id=p.account_id
          AND product_id=p.product_id AND variant=p.variant AND (valid_from<=%(end)s OR valid_from=p.opening_observation) ORDER BY (valid_from<=%(end)s) DESC,valid_from DESC LIMIT 1) costs ON true
        ORDER BY article,p.variant""",package_args(c,price_args(c,{**a,'start':a['end']}))).fetchall()
    columns=[('article','Артикул','text'),('title','Товар','text'),('product_id','ID ДМ','int'),
             ('variant','Размер (ID)','text'),('sku','SKU','text'),('barcodes','Штрихкоды','text')]
    if online:
        columns += [('base_price','Базовая цена, ₽','money'),('discount_pct','Скидка, %','num'),('price','Цена со скидкой, ₽','money'),
                    ('price_since','Цена из файла действует с','date')]
    columns += [('cost','Себестоимость, ₽','money' if online else 'edit_money'),('cost_since','Действует с','date'),('path','Тарифная категория','text'),
                ('kg','Вес, кг','num'),('litres','Объём, л','num')]
    if any(r['wb_size_day'] or r['wb_weight_day'] for r in data):
        columns += [('wb_weight_day','Вес из WB · дата','date'),('wb_cm','Габариты из WB, см','text'),
                ('wb_size_day','Габариты из WB · дата','date')]
    columns += [('commission_pct','Комиссия, %','num'),
                ('processing','Обработка, ₽','money'),('delivery','Доставка, ₽','money')]
    if online:
        columns += [('margin','Маржа заказа, ₽','money'),('margin_pct','Маржа, %','num')]
    else:
        columns += [('legacy_expenses','Расходы по прежнему ручному расчёту, ₽/шт.','money')]
    columns.append(('missing_inputs','Чего не хватает для расчёта','text'))
    for row in data:
        missing=[]
        for field,title in [('price','цена со скидкой'),('cost','себестоимость'),('commission','тарифная категория'),
                            ('kg','вес упаковки'),('litres','объём упаковки')]:
            if row[field] is None:
                missing.append(title)
        row['missing_inputs']=', '.join(missing)
        rate=row['commission']
        row['commission_pct']=None if rate is None else rate*100
        if all(row[k] is not None for k in ('price','cost','commission','processing','delivery')):
            row['margin']=row['price']*(1-rate)-row['cost']-row['processing']-row['delivery']
            row['margin_pct']=100*row['margin']/row['price'] if row['price'] else None
    result=table(c,shop,'dm_catalog',columns,data)
    result['plain']=True
    result['as_of']=str(a['end'])
    if not online:
        result['editable']='dm_cost'
    result['note']+=' Маржа заказа учитывает себестоимость, комиссию, обработку и доставку. Реклама принята за 0 ₽.'
    return result

def costs(c,shop,f):
    return economics(c,shop,f)

def prices(c,shop,f):
    return economics(c,shop,f,True)
