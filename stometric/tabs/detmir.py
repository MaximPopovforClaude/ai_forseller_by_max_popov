"""Таблицы Детского мира по сохранённым данным магазина."""
from zoneinfo import ZoneInfo
from ..detmir_price_sources import DISCOUNT_PCT, PRICE_HISTORY, archived, price_args

IDENTITY = [("product_id","ID товара","int"),("product_code","Код ДМ","text"),("sku","SKU","text"),
            ("title","Товар","text"),("variant","Размер (ID)","text")]


                                                                                            
                                                                                     
CATALOG = """
SELECT p.account_id,p.product_id,p.variant,p.day,p.sku,p.product_code,p.title,p.barcodes,p.status,p.schemes,
       p.base_price,p.action_price,p.fbo,p.fbs,p.discounted_price,p.article,NULL::date AS opening_observation
FROM dm_catalog_prices p WHERE p.account_id=%(shop)s AND p.day=(
      SELECT max(day) FROM dm_snapshots WHERE account_id=%(shop)s AND day<=%(end)s)
      AND (%(ids)s::bigint[] IS NULL OR p.product_id=ANY(%(ids)s))
UNION ALL
SELECT b.account_id,b.product_id,b.variant,%(end)s::date,p.sku,p.product_code,p.title,p.barcodes,NULL,NULL,
       NULL,NULL,CASE WHEN b.opening_day=%(end)s THEN b.opening_qty END,NULL,
       CASE WHEN b.day=%(end)s THEN b.price END,b.article,
       CASE WHEN b.day=%(end)s AND b.qty IS NOT NULL THEN b.day+1 END
FROM dm_opening_fbo_sales b LEFT JOIN dm_catalog_prices p
  ON (p.account_id,p.product_id,p.variant,p.day)=(b.account_id,b.product_id,b.variant,b.day+1)
WHERE b.account_id=%(shop)s AND %(end)s::date BETWEEN b.opening_day AND b.day
  AND (%(ids)s::bigint[] IS NULL OR b.product_id=ANY(%(ids)s))
  AND NOT EXISTS (SELECT FROM dm_snapshots WHERE account_id=%(shop)s AND day<=%(end)s)
"""


def table(c, shop, source, fields, records):
    state = c.execute("SELECT last_ok_at,last_error FROM collector_state WHERE account_id=%s AND collector=%s",
                      (shop,source)).fetchone() or {}
    ok = state.get("last_ok_at")
    note = ("Последнее обновление " + ok.astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y %H:%M МСК")
            if ok else "Первый полный отчёт ещё не загружен.")
    if state.get("last_error"):
        note += " · " + state["last_error"]
    return {"columns":[{"field":k,"title":t,"type":kind} for k,t,kind in fields],
            "rows":records,"note":note, "retry":30 if not ok and not state.get("last_error") else None,
            "empty":"За выбранный период и товары строк нет." if ok and not records else None}


def products(c,shop,f):
    """Последний полный каталог. Базовая и акционная цены в рублях. У размерного товара каждый размер показан отдельно."""
    ids = f.get("nm_ids")
    data = c.execute("WITH "+PRICE_HISTORY+""" SELECT day,product_id,variant,sku,product_code,title,barcodes,status,schemes,coalesce(h.base_price,p.base_price) base_price,"""+DISCOUNT_PCT+""" discount_pct,action_price,article,
        coalesce(h.price,p.discounted_price) sale_price,fbo,fbs FROM ("""+CATALOG+""") p
        LEFT JOIN LATERAL (SELECT valid_from,price,base_price,discount_pct FROM price_history h WHERE (h.product_id,h.variant)=(p.product_id,p.variant)
        AND h.valid_from<=least(%(end)s,(now() AT TIME ZONE 'Europe/Moscow')::date) ORDER BY valid_from DESC,priority DESC LIMIT 1) h ON true ORDER BY title,product_id,variant""",
        price_args(c,dict(shop=shop,ids=ids,end=f['date_to']))).fetchall()
    return table(c,shop,"dm_catalog",IDENTITY+[("article","Артикул продавца","text"),("sale_price","Цена со скидкой, ₽","money"),("barcodes","Штрихкоды","text"),("status","Статус","text"),
                 ("schemes","Схемы","text"),("base_price","Базовая цена, ₽","money"),
                 ("discount_pct","Скидка, %","num"),("action_price","Акционная цена, ₽","money"),("fbo","Остаток FBO, шт.","int"),("fbs","Остаток FBS, шт.","int")],data)


def stock(c,shop,f):
    """Два полных снимка дают изменение запаса. Снижение может быть связано с продажей, резервом или корректировкой."""
    ids = f.get("nm_ids")
    data = c.execute("""WITH days AS (SELECT day,lag(day) OVER(ORDER BY day) prev_day FROM dm_snapshots
        WHERE account_id=%s AND day<=%s)
        SELECT p.product_id,p.product_code,p.sku,p.title,p.variant,d.day,d.prev_day,
        p.fbo,p.fbs,p.fbo-b.fbo fbo_diff,p.fbs-b.fbs fbs_diff
        FROM days d JOIN dm_products p ON p.account_id=%s AND p.day=d.day
        LEFT JOIN dm_products b ON (b.account_id,b.day,b.product_id,b.variant)=(p.account_id,d.prev_day,p.product_id,p.variant)
        WHERE d.day>=%s AND (%s::bigint[] IS NULL OR p.product_id=ANY(%s))
        ORDER BY d.day DESC,p.title,p.product_id,p.variant""",(shop,f["date_to"],shop,f["date_from"],ids,ids)).fetchall()
    fields = [("day","Дата замера","date"),*IDENTITY,("fbo","Остаток FBO, шт.","int"),("fbo_diff","Изменение FBO, шт.","int"),
              ("fbs","Остаток FBS, шт.","int"),("fbs_diff","Изменение FBS, шт.","int"),("prev_day","Предыдущий замер","date")]
    return table(c,shop,"dm_catalog",fields,data)


def shipments(c,shop,f):
    """Поставки на склад площадки по дате поставки, до назначения даты — по дате создания. Количество указано по заявке."""
    ids = f.get("nm_ids")
    data = c.execute("""SELECT s.shipment_id,s.day,s.created_day,s.warehouse,s.status,s.cancelled,
        i->>'article' article,i->>'title' title,i->>'productCode' product_code,i->>'size' variant,
        (i->>'count')::int qty,(i->>'approvedCount')::int approved,(i->>'packedCount')::int packed
        FROM dm_shipments s LEFT JOIN LATERAL jsonb_array_elements(s.items) i ON true
        WHERE s.account_id=%s AND coalesce(s.day,s.created_day) BETWEEN %s AND %s
        AND (%s::bigint[] IS NULL OR EXISTS (SELECT FROM dm_products p WHERE p.account_id=s.account_id
        AND p.product_id=ANY(%s) AND p.product_code=i->>'productCode'))
        ORDER BY coalesce(s.day,s.created_day) DESC,s.shipment_id,article""",(shop,f["date_from"],f["date_to"],ids,ids)).fetchall()
    docs = c.execute("""SELECT doc_number,doc_day AS created_day,received_day AS day,i.product_code,i.article,i.title,i.variant,i.qty AS document_qty
        FROM dm_shipment_documents s CROSS JOIN LATERAL jsonb_to_recordset(s.items) AS i(
           product_id bigint,product_code text,article text,title text,variant text,qty bigint)
        WHERE s.account_id=%s AND coalesce(s.received_day,s.doc_day) BETWEEN %s AND %s
        AND (%s::bigint[] IS NULL OR i.product_id=ANY(%s))""",(shop,f["date_from"],f["date_to"],ids,ids)).fetchall()
    for row in data:
        row['source']='API ДМ'
    for row in docs:
        row['source']='УПД'
    data.extend(docs)
    data.sort(key=lambda r:str(r['day'] or r['created_day'] or ''),reverse=True)
    fields = [("source","Источник","text"),("doc_number","№ УПД","text"),("document_qty","По УПД, шт.","int"),("shipment_id","№ поставки","int"),("created_day","Создана","date"),("day","Дата поставки","date"),
              ("warehouse","Склад назначения","text"),("status","Статус","text"),("cancelled","Отменена","text"),
              ("product_code","Код ДМ","text"),("article","Артикул","text"),("title","Товар","text"),
              ("variant","Размер","text"),("qty","По заявке, шт.","int"),("approved","Согласовано, шт.","int"),("packed","Упаковано, шт.","int")]
    return table(c,shop,"dm_shipments",fields,data)


def orders(c,shop,f):
    """Заказы FBS по дате создания, товару и последнему полученному статусу. Один заказ может содержать несколько товаров."""
    ids = f.get("nm_ids")
    data = c.execute("""SELECT o.day,o.status,i->>'code' article,count(DISTINCT order_id) orders,
        sum((i->>'qty')::bigint) qty FROM dm_orders o CROSS JOIN LATERAL jsonb_array_elements(o.items) i
        WHERE o.account_id=%s AND o.day BETWEEN %s AND %s AND (%s::bigint[] IS NULL OR EXISTS
        (SELECT FROM dm_products p WHERE p.account_id=o.account_id AND p.product_id=ANY(%s)
         AND (i->>'code' IN (p.product_code,p.sku) OR i->>'code'=ANY(string_to_array(p.barcodes,', ')))))
        GROUP BY 1,2,3 ORDER BY 1 DESC,5 DESC,3""",(shop,f["date_from"],f["date_to"],ids,ids)).fetchall()
    return table(c,shop,"dm_orders",[("day","Дата заказа","date"),("article","Код товара","text"),
                 ("status","Статус заказа","text"),("orders","Заказы, шт.","int"),("qty","Заказано товаров, шт.","int")],data)

def files(c,shop,f):
    """Цены, тарифы, документы поставок и начальные остатки. История загрузок выбранного магазина."""
    from ..detmir_files import TITLES
    rows = c.execute("""SELECT file_name,kind,effective_day,positions,
        to_char(applied_at AT TIME ZONE 'Europe/Moscow','DD.MM.YYYY HH24:MI') AS uploaded
        FROM dm_file_imports WHERE account_id=%s ORDER BY applied_at DESC,id DESC""",(shop,)).fetchall()
    for row in rows:
        row['kind'] = TITLES.get(row['kind'],row['kind'])
        row['source']='Загрузка в кабинете'
    _, archive_history = archived(c,shop)
    rows.extend(reversed(archive_history))
    fields = [('source','Источник','text'),('uploaded','Загружен, МСК','text'),('file_name','Файл','text'),('kind','Тип','text'),
              ('effective_day','Дата данных','date'),('positions','Позиций','int')]
    return {'columns':[dict(field=k,title=t,type=v) for k,t,v in fields],'rows':rows,
            'plain':True,'empty':'В этом магазине пока нет загрузок через эту вкладку.'}
