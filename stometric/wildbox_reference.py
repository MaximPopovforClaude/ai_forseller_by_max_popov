"""Use only technical choices from a read-only Wildbox report reference."""
import hashlib
import json
import re
import threading
import time

from .wildbox_mcp import GAP_S, WildboxHTTPError, _catalog_types, _identifier, _properties, assistant_access, report_error

CACHE_SECONDS = 3600
_CACHE = {}
_LOCK = threading.Lock()
PRODUCT_GROUPS = ("wb_article", "wb_articles", "article", "articles", "product", "products", "sku",
                  "nm_id", "product_id", "by_article", "by_product", "card", "cards")
LABELS = {
    "breakdown": ("breakdowns", "available_breakdowns", "supported_breakdowns", "groupings", "breakdown"),
    "fields": ("fields", "available_fields", "supported_fields", "metrics", "columns"),
    "step": ("steps", "available_steps", "step"),
    "relation": ("relations", "relation_types", "relation"),
}


def identifier(value):
    return _identifier(value) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value)


def technical_name(item):
    return next((item[k] for k in ("key", "code", "value", "field", "field_name", "const", "id", "name")
                 if identifier(item.get(k))), None)


def choices(value):
    if isinstance(value, dict):
        for key in ("enum", "options", "values", "choices"):
            if isinstance(value.get(key), list):
                return choices(value[key])
        if any(k in value for k in ("type", "description", "items", "properties")):
            return []
        value = list(value)
    if not isinstance(value, list):
        return []
    result = []
    for item in value[:1024]:
        if isinstance(item, dict):
            item = technical_name(item)
        if identifier(item) and item not in result:
            result.append(item)
    return result


def metric_label(label):
    """Match full labels only. Percentage changes, orders and review totals are different metrics."""
    if not isinstance(label, str):
        return None
    label = re.sub(r"\s+", " ", label.strip().casefold()).replace("ё","е")
    label = re.sub(r"₽|\b(?:руб|rub)\b\.?", " ", label)
    label = re.sub(r"[ ()–—:/,·-]+", " ", label).strip()
    if label in {"вно", "vno", "выручка на отзыв", "выручка на отзыв вно", "вно выручка на отзыв",
                 "выручка на новые отзывы", "выручка по новым отзывам", "выручка по отзывам",
                 "выручка на основе отзывов вно", "вно выручка на основе отзывов", "revenue per review",
                 "выручка на основе новых отзывов", "выручка на основе новых отзывов вно",
                 "вно выручка на основе новых отзывов", "выручка по новым отзывам вно"}:
        return "vno"
    if label in {"средняя цена", "средняя цена за период", "average price"}:
        return "avg_price"
    if label in {"новые отзывы", "новых отзывов", "количество новых отзывов", "новых отзывов за период", "+ отзывов",
                 "новые отзывы за период", "new reviews", "new reviews count"}:
        return "reviews_diff"
    label = label.replace("церебро", "cerebro")
    if label in {"выручка cerebro", "cerebro выручка", "выручка по cerebro", "выручка с cerebro",
                 "выручка по алгоритму cerebro", "cerebro revenue", "revenue cerebro", "revenue with cerebro"}:
        return "cerebro_proceeds"
    return None


def metric_fields(fields):
    """Technical names are scoped to this report and its product grouping."""
    if isinstance(fields, dict):
        for wrapper in ("enum", "options", "values", "choices"):
            if isinstance(fields.get(wrapper), list):
                return metric_fields(fields[wrapper])
        fields = [{"key": k, **v} if isinstance(v, dict) else {"key": k, "title": v} for k, v in fields.items()]
    found = {}
    for item in (fields if isinstance(fields, list) else []):
        if not isinstance(item, dict):
            continue
        field = technical_name(item)
        if field:
            for k in ("label", "title", "display_name", "name", "description", "caption"):
                metric = metric_label(item.get(k))
                if metric:
                    found.setdefault(metric, field)
                    break
    return found


def vno_field(fields):
    return metric_fields(fields).get("vno")


def schema_metrics(item):
    """Some schemas document each selectable field only by its const and title."""
    from .wildbox_reports import resolved_property
    schema = item["inputSchema"]
    fields = resolved_property(schema, _properties(item).get("fields", {}))
    mapping = {}
    for spec in (fields, *fields.get("anyOf", []), *fields.get("oneOf", [])):
        if not isinstance(spec, dict) or not isinstance(spec.get("items"), dict):
            continue
        member = spec["items"]
        mapping.update(metric_fields([member, *member.get("oneOf", []), *member.get("anyOf", [])]))
    return mapping


def _add_fields(result, raw, group=None):
    names = choices(raw)
    if not names:
        return
    mapping = metric_fields(raw)
    if group:
        result.setdefault("group_fields", {})[group] = names
        if mapping:
            result.setdefault("group_metrics", {})[group] = mapping
        if "vno" in mapping:
            result.setdefault("group_vno", {})[group] = mapping["vno"]
    else:
        result["fields"] = names
        if mapping:
            result["metrics_map"] = mapping
        if "vno" in mapping:
            result["vno_field"] = mapping["vno"]


def text_choices(text):
    """A labelled line with an explicit list of literals, never examples in free prose."""
    from .wildbox_reports import FIELD_NAMES
    known = {name for aliases in FIELD_NAMES.values() for name in aliases}
    result = {}
    labels = {name.replace("_", " "): key for key, names in LABELS.items() for name in names}
    labels.update({"группировки":"breakdown", "доступные группировки":"breakdown",
                   "поля":"fields", "доступные поля":"fields", "шаги":"step"})
    columns = []
    for line in text[:32768].splitlines()[:256]:
                                                                          
        cells = [x.strip(" *`") for x in line.strip().strip("|").split("|")]
        if len(cells) == 2 and identifier(cells[0]) and (metric_label(cells[1]) or cells[0] in known):
            columns.append({"key":cells[0], "title":cells[1]})
        label, sep, values = line.partition(":")
        key = labels.get(label.strip(" #*-_").lower().replace("_", " "))
        if sep and key:
            tokens = re.split(r"[,|]", values.strip(" []*."))
            names = [token.strip(" «»'\"`*") for token in tokens]
            if names and all(identifier(name) for name in names):
                result[key] = names[:512]
    if columns:
        _add_fields(result, [*result.get("fields", []), *columns])
    return result


def project(value, depth=0):
    """Keep group-specific fields separate. Ignore unlabeled prose and unknown keys."""
    if depth > 8:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return text_choices(value)
    if not isinstance(value, dict) or value.get("error") or value.get("isError"):
        return {}
    result = {}
    for wrapper in ("result", "data", "reference", "parameters", "properties", "inputSchema", "available_values"):
        if isinstance(value.get(wrapper), dict) or (wrapper in ("result","data","reference") and isinstance(value.get(wrapper),str)):
            result.update(project(value[wrapper], depth+1))
    for key, names in LABELS.items():
        for label in names:
            accepted = choices(value.get(label))
            if accepted:
                result[key] = accepted
                if key == "fields":
                    _add_fields(result, value[label])
                break
    groups = next((value[k] for k in LABELS["breakdown"] if isinstance(value.get(k), (list, dict))), {})
    entries = groups.items() if isinstance(groups, dict) else (
        (next((row.get(k) for k in ("value","key","name","code","breakdown","id") if identifier(row.get(k))), None), row)
        for row in groups if isinstance(row, dict)
    )
    for group, row in entries:
        if group in PRODUCT_GROUPS and isinstance(row, dict):
            result["breakdown"] = list(dict.fromkeys([*result.get("breakdown", []), group]))
            for label in LABELS["fields"]:
                if choices(row.get(label)):
                    _add_fields(result, row[label], group)
                    break
    for label in ("fields_by_breakdown", "metrics_by_breakdown", "group_fields", "fields"):
        sections = value.get(label)
        if isinstance(sections, dict):
            for group, raw in sections.items():
                if isinstance(raw, dict) and set(raw) <= {"label", "name", "title", "description", "type", "caption"}:
                    continue
                if group in PRODUCT_GROUPS and isinstance(raw, (list, dict)) and choices(raw):
                    result["breakdown"] = list(dict.fromkeys([*result.get("breakdown", []), group]))
                    _add_fields(result, raw, group)
    return result


def _reference_response(response, name):
    if response.get("isError"):
        error = report_error(name, {}, response)
        if isinstance(error, WildboxHTTPError) and error.status == 429:
            raise error
        return {}
    result = project(response.get("structuredContent"))
    for block in response.get("content") or []:
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            for k, v in project(block["text"]).items():
                result.setdefault(k, v)
    return result


def read(client, catalog, item, *, followed_by_data=False, comparison=False):
    from .wildbox_reports import NOVEMBER_REPORTS
    if item["name"] not in NOVEMBER_REPORTS.values() or assistant_access(item) != "market_read":
        return {}
    refs = [r for r in catalog if r["name"] == "get_tool_reference"]
    if len(refs) != 1:
        return {}
    ref = refs[0]
    hints = ref.get("annotations") or {}
    props = _properties(ref)
    if (hints.get("readOnlyHint") is not True or hints.get("destructiveHint") is True
            or set(props) - {"tool", "breakdown", "fields"} or "tool" not in props
            or "string" not in _catalog_types(props["tool"])
            or set(ref["inputSchema"].get("required", [])) - {"tool"}):
        return {}
    signature = json.dumps([item, ref, comparison], sort_keys=True).encode()
    cache_key = (hashlib.sha256(client._token.encode()).digest(), hashlib.sha256(signature).digest())
    with _LOCK:
        hit = _CACHE.get(cache_key)
        if hit and time.monotonic() < hit[0]:
            return hit[1]
    response = client._rpc("tools/call", {"name": ref["name"], "arguments": {"tool": item["name"]}})["result"]
                                                                           
                                                                               
    if followed_by_data:
        time.sleep(GAP_S)
    result = _reference_response(response, ref["name"])
                                                                             
                                                                          
    if comparison and item["name"] == "get_market_sales" and "string" in _catalog_types(props.get("breakdown")):
        from .wildbox_reports import resolved_property, schema_values
        spec = resolved_property(item["inputSchema"], _properties(item).get("breakdown", {}))
        declared = schema_values(spec)
        groups = result.get("breakdown") or declared or [spec.get("default")]
        group = next((v for v in PRODUCT_GROUPS if v in groups and (not declared or v in declared)), None)
        ref_groups = schema_values(props["breakdown"])
        if group and group not in result.get("group_fields", {}) and (not ref_groups or group in ref_groups):
            focused = client._rpc("tools/call", {"name": ref["name"], "arguments": {
                "tool": item["name"], "breakdown": group}})["result"]
            if followed_by_data:
                time.sleep(GAP_S)
            details = _reference_response(focused, ref["name"])
            for source, target in (("fields", "group_fields"), ("metrics_map", "group_metrics"), ("vno_field", "group_vno")):
                entry = details.get(target, {}).get(group) or details.get(source)
                if entry:
                    result.setdefault(target, {})[group] = entry
    with _LOCK:
        if len(_CACHE) >= 256:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[cache_key] = (time.monotonic() + (CACHE_SECONDS if result else 60), result)
    return result
