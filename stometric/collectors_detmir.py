"""Детский мир. Независимые полные проходы каталога, поставок и заказов."""
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from psycopg.types.json import Jsonb

from . import vault
from .collectors import Ctx
from .detmir import CATALOG, FBO_SPEC, SHIPMENTS, Client, SourceError, numeric_id, rows

MOSCOW = ZoneInfo("Europe/Moscow")
EVERY = {"dm_catalog": 180, "dm_shipments": 120, "dm_orders": 60}
FIRST_LOAD = tuple(EVERY)


def connect_check(client_id, token):
    with httpx.Client(timeout=15) as http:
        page = Client(client_id, token, http).request("POST", CATALOG, json={"searchRequest": {}, "limit": 1})
        rows(page, "items")


def _positive(value):
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        return None
    return n if n.is_finite() and 0 < n < 10**12 else None


def package(variant, product):
    """Only use explicit measurement units and a complete tariff classification."""
    def measurements(obj):
        info = obj.get("package") or obj.get("packaging")
        if not isinstance(info,dict):
            info = {}
        kg = _positive(info.get("weightKg")) or _positive(obj.get("weightKg"))
        if kg is None:
            grams = _positive(info.get("weightGrams"))
            kg = grams / 1000 if grams else None
        litres = _positive(info.get("volumeLiters")) or _positive(obj.get("volumeLiters"))
        if litres is None:
            for unit,divisor in (("Cm",1000),("Mm",1000000)):
                edges = [_positive(info.get(edge+unit)) for edge in ("length","width","height")]
                if all(edges):
                    litres = edges[0]*edges[1]*edges[2]/divisor
                    break
        return kg,litres

    def title(key):
        value = product.get(key)
        if isinstance(value,dict):
            value = value.get("name") or value.get("title")
        return value.strip() if isinstance(value,str) and value.strip() else None

    parts = []
    for value in (title("category"),title("department"),title("subdepartment") or title("subDepartment")):
        if value is None:
            break
        parts.append(value)
    kg,litres = measurements(variant)
    parent_kg,parent_litres = measurements(product)
    return (" / ".join(parts) or None, title("productGroup"), kg or parent_kg, litres or parent_litres)


def discounted_price(prices, fields=None):
    """Цена витрины в рублях. Базовая, залоговая и цена отдельной акции не взаимозаменяемы."""
    def number(value):
        try:
            n = Decimal(str(value))
        except InvalidOperation:
            return None
        return n if n.is_finite() else None

    fields = fields or {}
    for key in [*(k for k,v in fields.items() if v=="price"),"discountedPrice","priceWithDiscount","discountPrice"]:
        price = number(prices.get(key))
        if price is not None and price > 0:
            return price
    base = number(prices.get("basePrice"))
    percent_key = next((k for k,v in fields.items() if v=="percent" and prices.get(k) is not None),"discountPercent")
    discount = number(prices.get(percent_key))
    if base and base > 0 and discount is not None and 0 <= discount < 100:
        return (base * (100-discount) / 100).quantize(Decimal(1), rounding=ROUND_DOWN) or None
    return None


def products(client):
    price_fields = None
    for p in client.products():
        ident = numeric_id(p.get("id"))
        sizes = p.get("sizes") or []
        if not isinstance(sizes, list):
            raise SourceError("Неполный список размеров")
        prices = p.get("prices") or {}
        for variant in sizes or [p]:
            size = str(variant.get("id") or "") if sizes else ""
            if sizes and not size:
                raise SourceError("Нет идентификатора размера")
            item_prices = variant.get("prices") or prices
            sale = discounted_price(item_prices, price_fields)
            if sale is None and item_prices and price_fields is None:
                price_fields = client.catalogue_price_fields()
                sale = discounted_price(item_prices, price_fields)
            yield (ident, size, variant.get("skuId"), variant.get("productCode"), p.get("title"),
                   ", ".join(variant.get("barcodes") or []), "Архив" if p.get("archive") else p.get("status"),
                   ", ".join(p.get("salesScheme") or []), (p.get("contract") or {}).get("number"),
                   item_prices.get("basePrice"), item_prices.get("actionPrice"), variant.get("fboStockLevel"),
                   variant.get("fbsStockLevel"), sale, variant.get("article") or p.get("article"),
                   *package(variant,p))


def fbo_slot(observed):
    local = observed.astimezone(MOSCOW)
    return local.replace(hour=(local.hour // 3) * 3, minute=0, second=0, microsecond=0)


def catalog(c, shop, client, observed=None):
    observed = observed or datetime.now(MOSCOW)
    day = observed.date()
    c.execute("""INSERT INTO dm_snapshots VALUES (%s,%s,%s) ON CONFLICT(account_id,day)
                 DO UPDATE SET observed_at=excluded.observed_at""", (shop,day,observed))
                                                                                           
    c.execute("DELETE FROM dm_products WHERE account_id=%s AND day=%s", (shop,day))
    c.execute("""CREATE TEMP TABLE dm_catalog_stage ON COMMIT DROP AS
        SELECT * FROM dm_catalog_prices WITH NO DATA""")
    count = 0
    with c.cursor() as cur, cur.copy("COPY dm_catalog_stage FROM STDIN") as copy:
        for record in products(client):
            copy.write_row((shop,day,*record))
            count += 1
    c.execute("""INSERT INTO dm_products(account_id,day,product_id,variant,sku,product_code,title,barcodes,status,schemes,
        contract,base_price,action_price,fbo,fbs) SELECT account_id,day,product_id,variant,sku,product_code,title,
        barcodes,status,schemes,contract,base_price,action_price,fbo,fbs FROM dm_catalog_stage""")
    c.execute("""INSERT INTO dm_product_details SELECT account_id,day,product_id,variant,discounted_price,article,
        tariff_path,item_group,weight_kg,litres FROM dm_catalog_stage""")
    slot = fbo_slot(observed)
    c.execute("""WITH sample AS (
        INSERT INTO dm_fbo_samples(account_id,slot,observed_at) VALUES (%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING account_id,slot)
        INSERT INTO dm_fbo_points(account_id,slot,product_id,variant,stock,price,sku,product_code,title,discounted_price)
        SELECT p.account_id,s.slot,p.product_id,p.variant,p.fbo,p.discounted_price,
               p.sku,p.product_code,p.title,p.discounted_price FROM dm_catalog_stage p JOIN sample s USING(account_id)
        WHERE p.day=%s AND (p.fbo IS NOT NULL OR 'FBO'=ANY(string_to_array(p.schemes,', ')))""",
        (shop,slot,observed,day))
    return count


def query_sets(c, shop, operation, sort, dated=False):
    required = {p["name"]:p for p in operation.get("parameters", [])
                if p.get("in") == "query" and p.get("required")}
    args = {"sort": sort} if "sort" in required else {}
    remaining = required.keys() - {"sort","offset","limit","pageToken"}
    if dated:
        today = datetime.now(MOSCOW).date()
        start = today - timedelta(days=29)
        for key in list(remaining):
            schema = required[key].get("schema", {})
            slug = key.lower()
            if slug in {"from","datefrom","createdfrom","createdatfrom","startdate"}:
                boundary = start
                end = False
            elif slug in {"to","dateto","createdto","createdatto","enddate"}:
                boundary = today
                end = True
            else:
                continue
            if schema.get("format") == "date":
                args[key] = boundary.isoformat()
            elif schema.get("format") == "date-time":
                dt = datetime.combine(boundary, datetime.max.time() if end else datetime.min.time(), MOSCOW)
                args[key] = dt.isoformat()
            else:
                continue
            remaining = remaining - {key}
    if not remaining:
        return [args]
    if remaining in ({"contractNumber"}, {"contract"}):
        contracts = c.execute("""SELECT DISTINCT contract FROM dm_products
            WHERE account_id=%s AND day=(SELECT max(day) FROM dm_snapshots WHERE account_id=%s)
            AND contract IS NOT NULL""", (shop,shop)).fetchall()
        if contracts:
            return [{**args,next(iter(remaining)):r["contract"]} for r in contracts]
    raise SourceError("Не удалось определить обязательные фильтры метода Детского мира")


def safe_day(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        if len(value)==10:
            return date.fromisoformat(value)
        dt = datetime.fromisoformat(value.replace("Z","+00:00"))
        return (dt.astimezone(MOSCOW) if dt.tzinfo else dt).date()
    except ValueError:
        raise SourceError("Не удалось распознать дату площадки") from None


def shipments(c, shop, client):
    count = 0
    try:
        paths = json.loads(client.public_doc(FBO_SPEC))["paths"]
    except (ValueError, KeyError, TypeError):
        paths = {}
    list_op = paths.get(SHIPMENTS, {}).get("get", {})
    item_op = paths.get(SHIPMENTS + "/{id}/items", {}).get("get", {})
    previous = {r["shipment_id"]: r["source_updated"] for r in c.execute(
        "SELECT shipment_id,source_updated FROM dm_shipments WHERE account_id=%s", (shop,))}
    seen = set()
    for params in query_sets(c,shop,list_op,"id,asc"):
        for sh in client.listing(SHIPMENTS, params):
            ident = numeric_id(sh.get("id"))
            if ident in seen:
                raise SourceError("В списке поставок повторился номер")
            seen.add(ident)
            updated = sh.get("updated")
            if updated and previous.get(ident) == updated:
                count += 1
                continue
            items = []
            for item_params in query_sets(c,shop,item_op,"productCode,asc"):
                for item in client.listing(f"{SHIPMENTS}/{ident}/items", item_params):
                    items.append({k:item.get(k) for k in ("productCode","article","title","size","count","approvedCount","packedCount")})
            c.execute("""INSERT INTO dm_shipments VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(account_id,shipment_id) DO UPDATE SET day=excluded.day,created_day=excluded.created_day,
                warehouse=excluded.warehouse,status=excluded.status,cancelled=excluded.cancelled,items=excluded.items,source_updated=excluded.source_updated""",
                      (shop,ident,safe_day(sh.get("shipmentDate")),safe_day(sh.get("created")),sh.get("warehouseTitle"),
                       sh.get("status") if not sh.get("deleted") else "DELETED",sh.get("cancelled"),Jsonb(items),updated))
            count += 1
    return count


def first(obj, *keys):
    return next((obj[k] for k in keys if obj.get(k) is not None), None)


def order_record(order):
    ident = first(order,"id","orderId","orderNumber")
    status = first(order,"status","orderStatus")
    day = safe_day(first(order,"created","createdAt","creationDate","orderDate"))
    if ident is None or day is None or not isinstance(status,str) or not status:
        raise SourceError("В ответе FBS не распознаны номер, статус или дата заказа")
    items = first(order,"items","orderItems","products","lines")
    if not isinstance(items,list) or not items:
        raise SourceError("В заказе FBS не получен состав")
    totals = defaultdict(int)
    for line in items:
        qty = first(line,"quantity","count","qty")
        product = line.get("product") or line
        code = first(product,"productCode","article","skuId","barcode")
        if type(qty) is not int or qty < 0 or code is None or str(code)=="":
            raise SourceError("В заказе FBS нет кода товара или количества")
        totals[str(code)] += qty
    return str(ident),day,status,[{"code":k,"qty":v} for k,v in totals.items()]


def orders(c, shop, client):
    endpoint, method, operation, detail = client.order_contract()
    seen = set()
    for params in query_sets(c,shop,operation,"id,asc",dated=True):
        for summary in client.order_pages(endpoint,method,operation,params):
            ident = first(summary,"id","orderId","orderNumber")
            if ident is None or str(ident) in seen:
                raise SourceError("Неполный или повторный номер заказа FBS")
            seen.add(str(ident))
            order = summary
            if detail and not first(order,"items","orderItems","products","lines"):
                if not re.fullmatch(r"[A-Za-z0-9_-]+",str(ident)):
                    raise SourceError("Неизвестный формат номера заказа FBS")
                found = client.request("GET", re.sub(r"\{\w+\}",str(ident),detail))
                if not isinstance(found,dict) or str(first(found,"id","orderId","orderNumber")) != str(ident):
                    raise SourceError("Площадка не подтвердила состав заказа FBS")
                order = found
            record = order_record(order)
            c.execute("""INSERT INTO dm_orders VALUES (%s,%s,%s,%s,%s) ON CONFLICT(account_id,order_id)
                DO UPDATE SET day=excluded.day,status=excluded.status,items=excluded.items""",
                      (shop,*record[:3],Jsonb(record[3])))
    return len(seen)


def due(c, shop):
    times = {r["collector"]:r["last_run_at"] for r in c.execute(
        "SELECT collector,last_run_at FROM collector_state WHERE account_id=%s", (shop,))}
    now = datetime.now(timezone.utc)
    result = []
    for name, minutes in EVERY.items():
        last = times.get(name)
        if name == "dm_catalog":
                                                                               
            if not last or last < fbo_slot(now) or (
                now-last >= timedelta(minutes=30) and not c.execute(
                    "SELECT 1 FROM dm_fbo_samples WHERE account_id=%s AND slot=%s",(shop,fbo_slot(now))).fetchone()
            ):
                result.append(name)
        elif not last or now-last >= timedelta(minutes=minutes):
            result.append(name)
    return result


def run_one(c, acc, name):
    methods = {"dm_catalog":catalog,"dm_shipments":shipments,"dm_orders":orders}
    if name not in methods or acc["marketplace"] != "detmir":
        raise ValueError("Неизвестный сборщик Детского мира")
    shop = acc["id"]
    lock = f"detmir:{shop}"
    if not c.execute("SELECT pg_try_advisory_lock(hashtext(%s)) ok",(lock,)).fetchone()["ok"]:
        return {"ok":False,"collector":name,"skipped":"Сбор уже идёт"}
    ctx = Ctx(c,acc,None)
    try:
        row = c.execute("SELECT enc,blocked_until FROM dm_connections WHERE account_id=%s",(shop,)).fetchone()
        if row["blocked_until"] and row["blocked_until"] > datetime.now(timezone.utc):
            return {"collector":name,"ok":False,"skipped":"Ожидание лимита API"}
        creds = json.loads(vault.decrypt(row["enc"]))
        with httpx.Client(timeout=30) as http:
            count = methods[name](c,shop,Client(creds["client_id"],creds["api_key"],http))
        ctx.save_state(name,ok=True)
        return {"ok":True,"collector":name,"rows":count}
    except Exception as exc:
        c.rollback()
                                                                                                     
        message = str(exc) if isinstance(exc,SourceError) else "Не удалось обработать данные Детского мира"
        if getattr(exc,"retry_at",None):
            c.execute("UPDATE dm_connections SET blocked_until=%s WHERE account_id=%s",(exc.retry_at,shop))
        ctx.save_state(name,ok=False,error=message)
        return {"ok":False,"collector":name,"error":message}
    finally:
        c.execute("SELECT pg_advisory_unlock(hashtext(%s))",(lock,))
        c.commit()
