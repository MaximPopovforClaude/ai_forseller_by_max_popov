"""Streamable HTTP client for the Wildbox account's read-only market analytics."""
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

ENDPOINT = "https://wildbox.ru/mcp/v2"
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_BYTES = 32 * 1024 * 1024
GAP_S = 10.5

                                                                                        
MARKET_READS = frozenset({
    "get_external_analytics", "get_external_trends", "get_article_dynamics", "get_article_frequency",
    "get_seller_dynamics", "get_subjects_grouped", "list_external_catalog", "list_sources",
    "find_bloggers_for_subject", "search_bloggers", "suggest_bloggers", "count_bloggers",
    "count_posts", "search_posts", "get_blogger_card", "get_blogger_scorecard", "get_blogger_subjects",
    "get_blogger_top_posts", "bloggers_card", "bloggers_posts", "bloggers_ids",
})
                                                                            
                                                                  
V2_MARKET_READS = frozenset({
    "find_market_ids", "find_market_niches", "find_market_niches_monthly", "find_market_trending_queries",
    "get_market_card", "get_market_card_attributes", "get_market_categories", "get_market_cluster_conversions",
    "get_market_delivery", "get_market_product_queries", "get_market_query_cluster", "get_market_sales",
    "get_market_search_queries", "get_market_seasonality", "get_market_trends",
    "seo_keywords", "seo_suggestions", "seo_positions", "seo_clusters", "seo_words", "seo_occurrence",
})
_PRIVATE = {"cabinet", "cabinets", "account", "accounts", "workspace", "workspaces", "internal",
            "user", "users", "autoreviews", "credentials", "token", "secret", "customer", "customers"}
_WRITE = {"add", "apply", "archive", "answer", "cancel", "change", "confirm", "control", "create",
          "delete", "edit", "execute", "hide", "import", "publish", "remove", "run", "save", "send",
          "set", "start", "stop", "submit", "unhide", "unpublish", "update", "upload", "write"}
_READ_REPORTS = {"analytics", "card", "categories", "counts", "dynamics", "filters", "frequency",
                 "history", "seasonality", "predict", "keyword", "product", "keywords", "list", "positions", "products", "queries", "search", "stats",
                 "subjects", "suggestions", "summary", "top", "trend", "trends"}


def _words(name):
    return set(re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", name).lower()))


def assistant_access(item):
    """Only public market reports can use a workspace credential in a shop-scoped chat."""
    name = item.get("name")
    if not _identifier(name):
        return "unverified"
    annotations = item.get("annotations", {})
    if not isinstance(annotations, dict):
        return "unverified"
    words = _words(name)
    fields = _properties(item)
    if (annotations.get("destructiveHint") is True or annotations.get("readOnlyHint") is False
            or words & _WRITE or any("confirm" in _words(k) for k in fields)):
        return "changes"
    if words & _PRIVATE or any(_words(k) & _PRIVATE for k in fields) or name in {"get_cross_mp_statistics", "find_product_by_identifier"}:
        return "cabinet_scope"
    schema = item.get("inputSchema")
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return "unverified"
    required = schema.get("required", [])
    if not isinstance(required, list) or any(not isinstance(k, str) or k not in fields for k in required):
        return "unverified"
    if name == "get_external_analytics" and not {"schema_name", "params"}.issubset(_field_map(fields)):
        return "unverified"
    if name in MARKET_READS:
        return "market_read"
    if name in V2_MARKET_READS and annotations.get("readOnlyHint") is True:
        return "market_read"
                                                                                 
                                                                                    
    if (annotations.get("readOnlyHint") is True and "external" in words and words & _READ_REPORTS
            and words <= _READ_REPORTS | {"external", "get", "read", "by", "market", "wb", "ozon",
                                         "competitors", "seo", "article", "articles", "brand", "brands",
                                         "seller", "sellers", "price", "prices", "daily", "monthly"}):
        return "market_read"
    return "unverified"


def _unsafe_argument(value):
    if isinstance(value, list):
        return any(_unsafe_argument(x) for x in value)
    if isinstance(value, dict):
        return any(not isinstance(k, str) or _words(k) & (_PRIVATE | {"confirm", "sql", "endpoint", "authorization", "password", "url", "method"})
                   or _unsafe_argument(v) for k, v in value.items())
    return False


class WildboxError(RuntimeError):
    pass


def _identifier(value):
    return (isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", value)
            and not re.search(r"[0-9a-fA-F]{16,}|[0-9]{7,}", value))


class CatalogMismatch(WildboxError):
    def __init__(self, reason, items):
        titles = {
            "empty": "Wildbox вернул пустой список инструментов",
            "missing": "В каталоге Wildbox не найден универсальный метод для автоматических отчётов",
            "contract": "Метод аналитики объявлен с другими параметрами или правами",
            "ambiguous": "В каталоге Wildbox несколько подходящих методов аналитики",
        }
        super().__init__(titles[reason])
        names = Counter(item["name"] for item in items)
        self.diagnostic = {"reason": reason, "message": titles[reason], "total": len(items), "tools": [],
                           "market_reads": sum(names[t["name"]] == 1 and assistant_access(t) == "market_read"
                                               and t["name"] != "get_external_analytics" for t in items)}
                                                                                                    
        for item in items:
            if len(self.diagnostic["tools"]) >= 50:
                break
            if _identifier(item["name"]):
                fields = _properties(item)
                self.diagnostic["tools"].append({"name": item["name"], "fields": [k for k in fields if _identifier(k)][:16]})


def _properties(item):
    schema = item.get("inputSchema")
    props = schema.get("properties") if isinstance(schema, dict) else None
    return props if isinstance(props, dict) else {}


def _catalog_types(spec):
    if not isinstance(spec, dict):
        return []
    variants = [spec]
    for key in ("anyOf", "oneOf"):
        if isinstance(spec.get(key), list):
            variants.extend(v for v in spec[key] if isinstance(v, dict))
    types = set()
    for variant in variants:
        declared = variant.get("type")
        for t in declared if isinstance(declared, list) else [declared]:
            if t in ("string", "integer", "number", "boolean", "array", "object", "null"):
                types.add(t)
    return sorted(types)


def _catalog_fields(schema):
    if not isinstance(schema, dict):
        return None
    props = schema.get("properties")
    if not isinstance(props, dict):
        return None
    if len(props) > 256:
        raise WildboxError("В методе Wildbox слишком много параметров для файла каталога")
    required = schema.get("required", [])
    fields = []
    for name, spec in props.items():
        if not _identifier(name):
            continue
        field = {"name": name, "types": _catalog_types(spec), "required": name in required if isinstance(required, list) else None}
        if isinstance(spec, dict) and "items" in spec:
            field["item_types"] = _catalog_types(spec["items"])
        fields.append(field)
    return {"fields": fields, "omitted": len(props) - len(fields)}


_ANALYTICS_FIELDS = {
    "schema_name": ("schema_name", "schemaName"),
    "params": ("params", "query_params", "queryParams"),
    "max_rows": ("max_rows", "maxRows"),
    "extra_fields": ("extra_fields", "extraFields"),
}


def _field_map(properties):
    return {key: next(name for name in names if name in properties)
            for key, names in _ANALYTICS_FIELDS.items() if sum(name in properties for name in names) == 1}


class WildboxHTTPError(WildboxError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Wildbox HTTP {status}")


class ReportParameterError(WildboxError):
    def __init__(self, name, fields):
        self.fields = set(fields)
        suffix = " (" + ", ".join(sorted(fields)) + ")" if fields else ""
        super().__init__(f"Wildbox отклонил параметры {name}{suffix}")


def report_error(name, args, detail):
    """Report a fixed reason without returning arbitrary provider text."""
    message = json.dumps(detail, ensure_ascii=False, default=str)[:16000].lower()
    if re.search(r"rate.?limit|too many requests|quota|квот|лимит запросов", message):
        return WildboxHTTPError(429)
    if re.search(r"forbidden|unauthori[sz]ed|permission denied|access denied|subscription|тариф|нет доступа", message):
        return WildboxError(f"Wildbox ограничил доступ к {name}. Проверьте доступность отчёта в тарифе.")
    if re.search(r"invalid|validation|unknown field|unsupported|required|allowed|not permitted|допустим|неверн|неизвестн|параметр", message):
        fields = [k for k in args if _identifier(k) and re.search(r"\b"+re.escape(k)+r"\b", message)]
        return ReportParameterError(name, fields)
    return WildboxError(f"Wildbox отклонил запрос {name}. Причину в ответе определить не удалось.")


class WildboxNetworkError(WildboxError, ConnectionError):
    pass


def link_token(url: str) -> str:
    """Only accept the provider's v2 endpoint. Never fetch a user-specified host."""
    match = re.fullmatch(re.escape(ENDPOINT) + r"/?\?wildbox_token=([A-Za-z0-9._~%-]+)", url.strip())
    if match and len(url) <= 8192 and not re.search(r"%(?![0-9A-Fa-f]{2})", match[1]):
        token = urllib.parse.unquote(match[1])
        if 1 <= len(token) <= 4000 and re.fullmatch(r"[!-~]+", token):
            return token
    raise WildboxError("Скопируйте персональную ссылку MCP v2 из кабинета Wildbox целиком")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _message(raw):
    try:
        msg = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise WildboxError("Wildbox вернул некорректный JSON") from None
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        raise WildboxError("Неизвестный формат ответа MCP Wildbox")
    return msg


def _response(stream, request_id):
    if stream.headers.get_content_type() != "text/event-stream":
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise WildboxError("Ответ Wildbox слишком большой")
        msg = _message(raw)
        if msg.get("id") == request_id:
            return msg
    else:
        size = 0
        data = []
        while size <= MAX_BYTES:
            line = stream.readline(MAX_BYTES - size + 1)
            size += len(line)
            if size > MAX_BYTES:
                raise WildboxError("Ответ Wildbox слишком большой")
            field = line.rstrip(b"\r\n")
            if not field and data:
                raw = b"\n".join(data).strip()
                data.clear()
                if raw:
                    msg = _message(raw)
                    if msg.get("id") == request_id and "method" not in msg:
                        return msg
            if not line:
                break
            if field.startswith(b"data:"):
                data.append(field[5:].lstrip(b" "))
    raise WildboxError("Wildbox не вернул результат запроса MCP")


class Client:
    def __init__(self, token: str):
        self._token = token
        self._url = ENDPOINT + "?" + urllib.parse.urlencode({"wildbox_token": token})
        self._open = urllib.request.build_opener(_NoRedirect).open
        self._headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        self._id = 0
        init = self._rpc("initialize", {"protocolVersion": VERSIONS[0], "capabilities": {},
                                        "clientInfo": {"name": "ai-stometric", "version": "2.0"}})["result"]
        version = init.get("protocolVersion")
        if version not in VERSIONS:
            raise WildboxError("Версия протокола MCP Wildbox не поддерживается")
        self._headers["MCP-Protocol-Version"] = version
        self._rpc("notifications/initialized", {}, notify=True)

    def _rpc(self, method, params, notify=False):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self._id += 1
            body["id"] = self._id
        req = urllib.request.Request(self._url, data=json.dumps(body).encode(), headers=self._headers, method="POST")
        try:
            with self._open(req, timeout=120) as stream:
                sid = stream.headers.get("Mcp-Session-Id")
                if sid and method == "initialize":
                    if not re.fullmatch(r"[!-~]{1,4096}", sid):
                        raise WildboxError("Некорректная сессия Wildbox")
                    self._headers["Mcp-Session-Id"] = sid
                if notify:
                    return {}
                msg = _response(stream, self._id)
        except urllib.error.HTTPError as exc:
            exc.close()
            raise WildboxHTTPError(exc.code) from None
        except (OSError, http.client.HTTPException):
            raise WildboxNetworkError("Не удалось получить ответ Wildbox по сети") from None
        if "error" in msg:
            error = msg["error"]
            code = error.get("code") if isinstance(error, dict) else None
            if method == "tools/call" and params.get("name") in V2_MARKET_READS:
                raise report_error(params["name"], params.get("arguments", {}), error)
            suffix = f" ({code})" if type(code) is int else ""
            raise WildboxError(f"Wildbox отклонил {method}{suffix}")
        if not isinstance(msg.get("result"), dict):
            raise WildboxError("Wildbox вернул неизвестный формат результата")
                                                                            
        result_text = json.dumps(msg["result"], ensure_ascii=False)
        if "wildbox_token=" in result_text.lower() or self._token in result_text:
            raise WildboxError("Ответ Wildbox содержит данные подключения")
        return msg

    def tools(self):
                                                                              
                                                                            
        if hasattr(self, "_report_catalog"):
            yield from self._report_catalog
            return
        cursor = None
        seen = set()
        total = 0
        for _ in range(100):
            result = self._rpc("tools/list", {"cursor": cursor} if cursor else {})["result"]
            items = result.get("tools")
            if not isinstance(items, list) or not all(isinstance(t, dict) and isinstance(t.get("name"), str) for t in items):
                raise WildboxError("Wildbox вернул неизвестный формат списка инструментов")
            total += len(items)
            if total > 2048:
                raise WildboxError("Каталог превышает предел в 2048 инструментов")
            yield from items
            cursor = result.get("nextCursor")
            if not cursor:
                return
            if not isinstance(cursor, str) or cursor in seen:
                break
            seen.add(cursor)
        raise WildboxError("Не удалось прочитать список инструментов Wildbox полностью")

    def catalog_file(self, *, guide=False):
        """Project names and declared types only. Discovery never executes a listed tool."""
        catalog, candidates = [], []
        total = size = 0
        for item in self.tools():
            total += 1
            if total > 2048:
                raise WildboxError("Каталог превышает предел в 2048 инструментов")
            if not _identifier(item["name"]):
                continue
            if "external" in item["name"].lower() and "analytics" in item["name"].lower():
                candidates.append(item)
            hints = item.get("annotations")
            entry = {"name": item["name"], "stometric": assistant_access(item), "input": _catalog_fields(item.get("inputSchema")),
                     "output": _catalog_fields(item.get("outputSchema")),
                     "annotations": {k: hints[k] for k in ("readOnlyHint", "destructiveHint")
                                     if isinstance(hints, dict) and type(hints.get(k)) is bool}}
            if guide:
                from .wildbox_guide import purpose
                entry["purpose"] = purpose(item)
            size += len(json.dumps(entry))
            if size > 4 * 1024 * 1024:
                raise WildboxError("Файл каталога Wildbox превышает 4 МБ")
            catalog.append(entry)
        names = Counter(row["name"] for row in catalog)
        for row in catalog:
            if names[row["name"]] != 1:
                row["stometric"] = "unverified"
        try:
            universal = self.analytics_tool(candidates)["name"]
        except CatalogMismatch:
            universal = None
        for row in catalog:
            if row["name"] == universal:
                row["stometric"] = "market_read"
                row["call_as"] = "get_external_analytics"
            elif row["name"] == "get_external_analytics":
                row["stometric"] = "unverified"
        return {"total": total, "omitted": total - len(catalog), "tools": catalog,
                "access_counts": dict(Counter(row["stometric"] for row in catalog))}

    def analytics_tool(self, items=None):
        """Resolve the account's advertised contract, accepting a renamed read-only method only if unambiguous."""
        items = list(self.tools() if items is None else items)
        exact, aliases = [], []
        reason = "missing" if items else "empty"
        for item in items:
            words = _words(item["name"])
            if not {"external", "analytics"} <= words:
                continue
            reason = "contract"
            annotations = item.get("annotations", {})
            if not isinstance(annotations, dict):
                continue
            if (annotations.get("destructiveHint") is True or annotations.get("readOnlyHint") is False
                    or not words <= _READ_REPORTS | {"external", "other", "get", "read", "query", "report", "wb", "v2"}
                    or any(_words(k) & (_PRIVATE | {"confirm"}) for k in _properties(item))):
                continue
            fields = _field_map(_properties(item))
            if not {"schema_name", "params"}.issubset(fields):
                continue
            required = item["inputSchema"].get("required", [])
            if not isinstance(required, list) or any(key not in fields.values() for key in required):
                continue
            readonly = annotations.get("readOnlyHint")
            if item["name"] == "get_external_analytics" and readonly is not False:
                exact.append(item)
            elif readonly is True:
                aliases.append(item)
        candidates = exact or aliases
        if len(candidates) != 1:
            raise CatalogMismatch("ambiguous" if candidates else reason, items)
        if sum(item["name"] == candidates[0]["name"] for item in items) != 1:
            raise CatalogMismatch("ambiguous", items)
        return candidates[0]

    def resolve_read(self, tool, args):
        if not isinstance(args, dict) or _unsafe_argument(args):
            raise WildboxError("Эти параметры выходят за рамки рыночной аналитики")
        name = tool
        if tool == "get_external_analytics":
            item = self.analytics_tool()
            if not re.fullmatch(r"external(?:\.[a-z0-9_]+)+", str(args.get("schema_name", ""))):
                raise WildboxError("Нужна схема внешней аналитики Wildbox")
            name = item["name"]
            schema = item["inputSchema"]
            props = _properties(item)
            mapping = _field_map(props)
            if any(key not in _ANALYTICS_FIELDS for key in args):
                raise WildboxError("Неизвестный параметр внешней аналитики")
            args = {mapping.get(k, k): v for k, v in args.items()}
            extra = mapping.get("extra_fields")
            fields = props.get(extra)
            if isinstance(fields, dict) and fields.get("type") == "array" and isinstance(args.get(extra), str):
                args[extra] = args[extra].split(",")
            if set(schema.get("required") or []) - args.keys() or (
                    schema.get("additionalProperties") is False and args.keys() - schema["properties"].keys()):
                raise WildboxError("Параметры аналитики несовместимы с методом в этом кабинете Wildbox")
        else:
            matches = [item for item in self.tools() if item["name"] == tool]
            if len(matches) != 1 or assistant_access(matches[0]) != "market_read":
                raise WildboxError("Метод недоступен для чтения рыночных данных этого магазина")
            schema = matches[0].get("inputSchema") or {}
            if args.keys() - _properties(matches[0]).keys() or set(schema.get("required") or []) - args.keys():
                raise WildboxError("Проверьте параметры метода в wildbox_help")
            mapping = _field_map(_properties(matches[0]))
            if "schema_name" in mapping and not re.fullmatch(r"external(?:\.[a-z0-9_]+)+", str(args.get(mapping["schema_name"], ""))):
                raise WildboxError("Нужна схема внешней аналитики Wildbox")
        return name, args

    def report_reference(self, report):
        from . import wildbox_reference
        from .wildbox_reports import NOVEMBER_REPORTS
        if report not in NOVEMBER_REPORTS.values():
            raise WildboxError("Справочник доступен только для рыночных отчётов сервиса")
        items = list(self.tools())
        matches = [item for item in items if item["name"] == report]
        if len(matches) != 1 or assistant_access(matches[0]) != "market_read":
            raise WildboxError("Метод недоступен для чтения рыночных данных этого магазина")
        return wildbox_reference.read(self, items, matches[0])

    def report_method(self, args, *, read_reference=False):
        from .wildbox_reports import NOVEMBER_REPORTS, comparison_request, resolve_native
        from . import wildbox_reference
        items = list(self.tools())
        exact = [item for item in items if item["name"] == NOVEMBER_REPORTS.get(args.get("schema_name"))]
        if exact:
            reference = {}
            if read_reference and len(exact) == 1:
                comparison = comparison_request(args)
                reference = wildbox_reference.read(self, items, exact[0], followed_by_data=True, comparison=comparison)
                if comparison:
                    mapping = {**wildbox_reference.schema_metrics(exact[0]), **reference.get("metrics_map", {})}
                    reference = {**reference, "metrics_map":mapping}
            self._report_reference=reference
            return resolve_native(items, args, reference)
        try:
            self.analytics_tool(items)
        except CatalogMismatch:
            return resolve_native(items,args)
        if args.get("schema_name") == "external.keywords.list" and not ({"period","date_from","date_to"} & args["params"].keys()):
            args = {**args, "params": {**args["params"], "period": 30}}
                                                                                
                                                                          
        if args.get("schema_name")=="external.products.top" and isinstance(args.get("extra_fields"),str):
            args={**args,"extra_fields":",".join(k for k in args["extra_fields"].split(",") if k not in ("vno","avg_price","cerebro_proceeds"))}
        return "get_external_analytics", args

    def product_report(self, args):
        """Resolve an internal market dataset against the connected account's catalog."""
        from .wildbox_reports import cerebro_active, normalize, reference_mapping
        self._report_catalog = list(self.tools())
        try:
            name, inputs = self.report_method(args, read_reference=True)
            try:
                data = self.call(name, **inputs)
            except ReportParameterError as exc:
                                                                             
                                                                                    
                if name not in V2_MARKET_READS or exc.fields != {"fields"} or "fields" not in inputs:
                    raise
                item = next(item for item in self._report_catalog if item["name"] == name)
                if "fields" in item["inputSchema"].get("required", []):
                    raise
                time.sleep(GAP_S)
                data = self.call(name, **{k: v for k, v in inputs.items() if k != "fields"})
            reference=getattr(self,"_report_reference",{})
            return normalize(args["schema_name"], data, args,
                             mapping=reference_mapping(reference, inputs.get("breakdown")),
                             cerebro_requested=cerebro_active(inputs) is True)
        finally:
            self._report_reference={}
            del self._report_catalog

    def call(self, tool: str, **args):
        dataset = args.get("schema_name")
        name, args = self.resolve_read(tool, args)
        for attempt in range(3):
            result = self._rpc("tools/call", {"name": name, "arguments": args})["result"]
            blocks = result.get("content") or []
            parts = [b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str)]
            if result.get("isError"):
                delay = re.search(r"(?:retry after|available in)\s+(\d{1,6})\b", " ".join(parts), re.I)
                if delay and attempt < 2 and int(delay[1]) <= 120:
                    time.sleep(max(GAP_S, int(delay[1]) + 1))
                    continue
                if delay:
                    raise WildboxHTTPError(429)
                if name in V2_MARKET_READS:
                    raise report_error(name, args, [parts, result.get("structuredContent")])
                raise WildboxError("Wildbox отклонил запрос инструмента")
            value = result.get("structuredContent")
            parsed_text = value is None
            if value is None:
                try:
                    try:
                        value = json.loads("\n".join(parts))
                    except ValueError:
                        if len(parts) < 2 or name not in V2_MARKET_READS:
                            raise
                        value = [json.loads(part) for part in parts]
                except (ValueError, RecursionError):
                    raise WildboxError("Wildbox вернул неизвестный формат данных инструмента") from None
            if isinstance(value, dict) and set(value) == {"result"}:
                value = value["result"]
            if name in V2_MARKET_READS and isinstance(value, str):
                parsed_text = True
                try:
                    value = json.loads(value)
                except (ValueError, RecursionError):
                    raise WildboxError(f"Wildbox вернул ответ {name} в неизвестном формате") from None
            if parsed_text:
                decoded = json.dumps(value, ensure_ascii=False)
                if self._token in decoded or "wildbox_token=" in decoded.lower():
                    raise WildboxError("Ответ Wildbox содержит данные подключения")
            if isinstance(value, dict) and (value.get("error") or value.get("isError") or value.get("success") is False):
                if name in V2_MARKET_READS:
                    raise report_error(name, args, value.get("error") or value.get("message") or value.get("detail"))
                raise WildboxError("Wildbox сообщил об ошибке при подготовке отчёта")
            if tool == "get_external_analytics":
                if not isinstance(value, dict):
                    raise WildboxError("В ответе нет данных аналитики Wildbox")
                if dataset in ("external.products.top", "external.products.keywords", "external.keywords.list"):
                    if not isinstance(value.get("rows"), list):
                        raise WildboxError("В ответе Wildbox нет таблицы для запрошенной схемы")
            return value
