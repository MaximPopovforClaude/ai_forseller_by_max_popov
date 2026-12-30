"""Read-only Seller API. Only normalized product and fulfilment data leave this client."""
import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

ORIGIN = "https://api.detmir.market"
CATALOG = "/public/api/seller/v1/products/search"
SHIPMENTS = "/public/api/seller/fbo/v1/shipments"
FBO_SPEC = "/v3/api-docs/shipments/public-api-shipments-fbo"
                                                                                      
ORDER_ROOT = r"/public/api/seller/(?:fbs/v[0-9]+|v[0-9]+/fbs)/(?:customer-)?orders"
ORDER_LIST = re.compile(ORDER_ROOT + r"(?:/(?:list|search))?")
ORDER_DETAIL = re.compile(ORDER_ROOT + r"/[A-Za-z0-9_-]+")
FBO_ITEMS = re.compile(re.escape(SHIPMENTS) + r"/\d+/items")


class SourceError(ValueError):
    pass


def rows(page, key):
    result = page.get(key) if isinstance(page, dict) else None
    if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
        raise SourceError("Площадка вернула неполный список")
    return result


def numeric_id(value):
    if type(value) is not int or value < 1:
        raise SourceError("У позиции нет идентификатора")
    return value


class Client:
    def __init__(self, client_id, key, http):
        if not all(isinstance(v, str) and v.strip() and v.strip().isascii()
                   and v.strip().isprintable() for v in (client_id, key)):
            raise SourceError("Проверьте Client ID и API-ключ")
        self.headers = {"client-id": client_id.strip(), "api-key": key.strip()}
        self.http = http
        self.last = 0

    def request(self, method, path, **kwargs):
        listing = ORDER_LIST.fullmatch(path)
        allowed = (method == "POST" and (path == CATALOG or (listing and path.endswith(("/list", "/search"))))
                   or method == "GET" and (path == SHIPMENTS or FBO_ITEMS.fullmatch(path)
                                          or listing or ORDER_DETAIL.fullmatch(path)))
        if not allowed:
            raise SourceError("Метод чтения Детского мира не поддерживается")
        time.sleep(max(0, .8 - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        try:
            r = self.http.request(method, ORIGIN + path, headers=self.headers, follow_redirects=False, **kwargs)
        except httpx.HTTPError:
            raise SourceError("Не удалось связаться с API Детского мира") from None
        if r.status_code == 429:
            wait = r.headers.get("X-Rate-Limit-Retry-After-Seconds") or r.headers.get("Retry-After") or ""
            delay = int(wait) if wait.isdecimal() and len(wait) < 9 else 60
            error = SourceError("Достигнут лимит запросов Детского мира")
            error.retry_at = datetime.now(timezone.utc) + timedelta(seconds=max(1, delay))
            raise error
        if r.status_code != 200:
            raise SourceError(f"Детский мир вернул HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise SourceError("Детский мир вернул ответ без JSON") from None

    def products(self):
        body = {"searchRequest": {}, "limit": 100}
        seen = set()
        while True:
            page = self.request("POST", CATALOG, json=body)
            yield from rows(page, "items")
            token = page.get("nextPageToken")
            if token is None or token == "":
                return
            if not isinstance(token, str) or token in seen:
                raise SourceError("Повторилась страница каталога")
            seen.add(token)
            body = {**body, "pageToken": token}

    def public_doc(self, path):
                                                                           
        try:
            r = self.http.get(ORIGIN + path, follow_redirects=False)
            if r.status_code == 200:
                return r.text
        except httpx.HTTPError:
            pass
        return ""

    def catalogue_price_fields(self):
        """Read only the price schema linked to product search, without seller headers."""
        try:
            spec = json.loads(self.public_doc("/v3/api-docs/products"))
            response = spec["paths"][CATALOG]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
            schemas = spec["components"]["schemas"]
            def resolve(node):
                for _ in range(8):
                    ref = node.get("$ref")
                    if not ref:
                        return node
                    if not ref.startswith("#/components/schemas/"):
                        break
                    node = schemas[ref.rsplit("/", 1)[1]]
                return {}
            items = resolve(resolve(response)["properties"]["items"])["items"]
            product = resolve(items)["properties"]
            candidates = [product.get("prices", {})]
            size = resolve(product.get("sizes", {})).get("items", {})
            candidates.append(resolve(size).get("properties", {}).get("prices", {}))
            found = {}
            for prices in candidates:
                for key, prop in resolve(prices).get("properties", {}).items():
                    field = resolve(prop)
                    if field.get("type") not in ("number","integer"):
                        continue
                    label = (field.get("description") or field.get("title") or "").strip().lower().rstrip(".")
                    if re.fullmatch(r"(?:розничная )?цена (?:со скидкой|с уч[её]том скидки)(?:[, ]+(?:в )?(?:₽|рублях|руб))?", label):
                        found[key] = "price"
                    if re.fullmatch(r"(?:процент скидки|скидка[, (]+(?:в процентах|%)[)]?)", label):
                        found[key] = "percent"
            return found
        except (ValueError, KeyError, TypeError, AttributeError):
            return {}

    def order_contract(self):
                                                                                 
        candidates = []
        config = self.public_doc("/v3/api-docs/swagger-config")
        try:
            entries = json.loads(config).get("urls", [])
            candidates.extend(e["url"] for e in entries if "fbs" in e.get("name", "").lower())
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        scalar = self.public_doc("/scalar/")
        candidates.extend(re.findall(r'/v3/api-docs/[\w./-]+', scalar))
        candidates.extend(["/v3/api-docs/shipments/public-api-shipments-fbs",
                           "/v3/api-docs/orders/public-api-orders-fbs"])
        for url in dict.fromkeys(candidates):
            path = urlsplit(url).path
            if not re.fullmatch(r"/v3/api-docs/[\w/-]+", path):
                continue
            try:
                ops = json.loads(self.public_doc(path))["paths"]
            except (ValueError, TypeError, KeyError):
                continue
            for endpoint, methods in ops.items():
                if not ORDER_LIST.fullmatch(endpoint):
                    continue
                method = "get" if "get" in methods else "post" if endpoint.endswith(("/list", "/search")) and "post" in methods else None
                if method:
                    base = re.sub(r"/(list|search)$", "", endpoint)
                    detail = next((p for p,v in ops.items() if "get" in v and re.fullmatch(
                        re.escape(base) + r"/\{\w+\}", p)), None)
                    return endpoint, method.upper(), methods[method], detail
        raise SourceError("Не удалось подтвердить метод списка заказов FBS по документации площадки")

    def order_pages(self, path, method, operation, filters):
        names = {p["name"] for p in operation.get("parameters", []) if p.get("in") == "query"}
        if "pageToken" not in names:
            yield from self.listing(path, filters, method)
            return
        query = {**filters, "limit": 100}
        seen = set()
        while True:
            page = self.request(method, path, params=query)
            key = next((k for k in ("orders", "items", "results") if k in page), "orders")
            yield from rows(page, key)
            token = page.get("nextPageToken")
            if token is None or token == "":
                return
            if not isinstance(token, str) or token in seen:
                raise SourceError("Повторилась страница заказов FBS")
            seen.add(token)
            query["pageToken"] = token

    def listing(self, path, params=None, method="GET"):
        offset = 0
        total = None
        while True:
            query = {**(params or {}), "limit": 100, "offset": offset}
            page = (self.request("GET", path, params=query) if method == "GET"
                    else self.request("POST", path, json=query))
            items = rows(page, "results")
            meta = page.get("meta")
            if (not isinstance(meta, dict) or type(meta.get("count")) is not int
                    or meta["count"] < 0 or meta.get("offset") != offset):
                raise SourceError("Площадка не подтвердила полноту страницы")
            if total is None:
                total = meta["count"]
            if total != meta["count"] or offset + len(items) > total:
                raise SourceError("Список изменился во время чтения")
            yield from items
            offset += len(items)
            if offset == total:
                return
            if not items:
                raise SourceError("В списке пропущена страница")
