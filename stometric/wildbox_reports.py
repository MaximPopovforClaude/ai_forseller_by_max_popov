"""Map the service's public market datasets to advertised read-only MCP reports."""
from datetime import date, timedelta
import re
from math import isfinite

from .config import today_msk
from .wildbox_reference import PRODUCT_GROUPS, metric_fields, metric_label, technical_name
from .wildbox_mcp import WildboxError, _catalog_types, _properties, _unsafe_argument, _words, assistant_access

                                                                                           
METHODS = {
    "external.products.top": ("external_products_top","external_products_list","external_products_stats"),
    "external.products.keywords": ("external_products_keywords","external_product_keywords","external_article_keywords","external_product_queries","get_article_frequency"),
    "external.seasonality.predict": ("external_seasonality_predict","external_keyword_monthly_frequency","external_keywords_monthly_frequency"),
    "external.keywords.list": ("external_keywords_list",),
    "external.keywords.suggestions": ("external_keywords_suggestions","external_search_suggestions"),
}
NOVEMBER_REPORTS = {
    "external.products.top": "get_market_sales",
    "external.products.keywords": "get_market_product_queries",
    "external.seasonality.predict": "get_market_seasonality",
    "external.keywords.list": "seo_keywords",
    "external.keywords.suggestions": "seo_suggestions",
}
FIELD_NAMES = {
    "id": ("wb_article", "nm_id", "product_id", "article", "id"),
    "name": ("name", "product_name", "title"), "seller": ("wb_seller_id", "seller_id", "seller"),
    "brand": ("wb_brand_id", "brand_id", "brand"), "subject": ("subject", "subject_name"),
    "vno": ("vno", "revenue_by_reviews", "revenue_by_new_reviews", "review_revenue", "revenue_per_review",
            "proceeds_by_reviews", "proceeds_by_new_reviews", "proceeds_per_review", "reviews_proceeds", "revenue_by_feedbacks",
            "proceeds_by_feedbacks", "feedbacks_proceeds", "feedbacks_revenue", "reviews_revenue",
            "revenue_from_reviews", "proceeds_from_reviews", "proceeds_per_feedback", "vno_rub", "ВНО"),
    "cerebro_proceeds": ("cerebro_proceeds", "cerebro_revenue", "revenue_cerebro", "proceeds_cerebro",
                          "revenue_with_cerebro", "proceeds_with_cerebro", "revenue_by_cerebro", "proceeds_by_cerebro"),
    "reviews_diff": ("reviews_diff", "feedbacks_diff", "new_feedbacks", "new_feedbacks_count", "feedbacks_count_diff", "new_reviews", "new_reviews_count", "reviews_growth_count", "reviews_count_diff"),
    "avg_price": ("avg_price", "average_price", "price_avg", "price_average", "Средняя цена", "Средняя цена, ₽"),
    "proceeds": ("proceeds", "revenue"), "orders": ("orders", "orders_count"),
    "price": ("price", "discounted_price"), "old_price": ("old_price", "price_before_discount"),
    "quantity": ("quantity", "stock", "stock_quantity"), "reviews": ("reviews", "reviews_count"),
    "lost_proceeds": ("lost_proceeds", "lost_revenue"), "frequency": ("frequency", "query_frequency", "wb_frequency"),
    "price_per_position": ("price_per_position",), "weighted_price_per_position": ("weighted_price_per_position",),
}
ALIASES = {"product_id":("product_id","nm_id","wb_article","article"),"product_ids":("product_ids","nm_ids","wb_articles","articles"),
           "keyword":("keyword","query","phrase"),"wb_search":("wb_search","keyword","query","search"),
           "seller_ids":("seller_ids","sellers"), "similar":("similar","similar_to"),
           "date_from":("date_from","start_date"),"date_to":("date_to","end_date")}


def parameter(props, key):
    for alias in ALIASES.get(key,(key,)):
        for name in props:
            if re.sub(r"(?<!^)(?=[A-Z])","_",name).lower()==alias:
                return name
    return None


def schema_values(spec, *, array=False):
    """Enums can sit behind an optional (anyOf) or a nested array item."""
    if not isinstance(spec, dict):
        return []
    if array:
        values = schema_values(spec.get("items"))
    else:
        values = [v for v in spec.get("enum", []) if isinstance(v, str)]
        if isinstance(spec.get("const"), str):
            values.append(spec["const"])
    for branch in (*spec.get("oneOf", []), *spec.get("anyOf", [])):
        values.extend(schema_values(branch, array=array))
    return values


def option(spec, candidates):
    enum = schema_values(spec)
    if enum:
        return next((v for v in candidates if v in enum), None)
                                                                         
                                                      
    words = re.findall(r"[a-z][a-z0-9_]*", (spec or {}).get("description", "").lower())
    return next((v for v in candidates if v in words), candidates[0])


def resolved_property(schema, spec, seen=()):
    """Dereference only local input definitions, including optional array item types."""
    if not isinstance(spec, dict):
        return {}
    ref = spec.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        if ref in seen:
            return {}
        target = schema.get("$defs", {}).get(ref[len("#/$defs/"):])
        if isinstance(target, dict):
            return resolved_property(schema, {**target, **{k:v for k,v in spec.items() if k != "$ref"}}, (*seen, ref))
    result = dict(spec)
    for key in ("anyOf", "oneOf"):
        if isinstance(spec.get(key), list):
            result[key] = [resolved_property(schema, branch, seen) for branch in spec[key]]
    if isinstance(spec.get("items"), dict):
        result["items"] = resolved_property(schema, spec["items"], seen)
    return result


CEREBRO_FLAGS = ("use_cerebro", "cerebro", "with_cerebro", "cerebro_enabled", "enable_cerebro", "is_cerebro")
CEREBRO_MODES = ("revenue_mode", "proceeds_mode", "sales_mode", "calculation_mode", "algorithm")


def comparison_request(request):
    extra = request.get("extra_fields") or []
    return (request.get("schema_name") == "external.products.top" and
            "cerebro_proceeds" in (extra.split(",") if isinstance(extra, str) else extra if isinstance(extra, list) else []))


def cerebro_option(props):
                                                                  
    for key in CEREBRO_FLAGS:
        if "boolean" in _catalog_types(props.get(key)):
            return {key: True}
    for key in CEREBRO_MODES:
        for value in schema_values(props.get(key)):
            if value.casefold() in ("cerebro", "церебро"):
                return {key: value}
    return {}


def cerebro_active(meta):
    if not isinstance(meta, dict):
        return None
    for k in CEREBRO_FLAGS:
        if type(meta.get(k)) is bool:
            return meta[k]
    for k in CEREBRO_MODES:
        if isinstance(meta.get(k), str):
            return meta[k].casefold() in ("cerebro", "церебро")
    return None


def reference_mapping(reference, group):
    allowed = reference.get("group_fields", {}).get(group)
    mapping = {k:v for k,v in reference.get("metrics_map", {}).items() if allowed is None or v in allowed}
    mapping.update(reference.get("group_metrics", {}).get(group, {}))
    field = reference.get("group_vno", {}).get(group)
    if not field and not allowed:
        field = reference.get("vno_field")
    if field:
        mapping["vno"] = field
    return mapping


def november_args(item, dataset, request, props, reference=None):
    """Translate filters for this named contract before applying type/required checks."""
    reference = reference or {}
    def allowed(key, *, array=False):
        declared = schema_values(props.get(key), array=array)
        documented = reference.get(key)
        if key == "fields":
            documented = reference.get("group_fields", {}).get(values.get("breakdown"), documented)
        if documented is None:
            return declared
        return [v for v in documented if not declared or v in declared]

    def select(key, candidates):
        if reference.get(key) or schema_values(props.get(key)):
            return next((v for v in candidates if v in allowed(key)), None)
        return option(props.get(key), candidates)

    values = dict(request["params"])
    if "wb_search" in values:
        values["search_query"] = values.pop("wb_search")
    if "seller_ids" in values:
        values["wb_seller_ids"] = values.pop("seller_ids")
    if dataset == "external.products.top":
        if "similar" in values:
            values["related_wb_article"] = values.pop("similar")
            values["relation"] = select("relation", ("similar", "similar_products", "similar_articles"))
        if "breakdown" in props:
            spec = props["breakdown"]
            if allowed("breakdown") or reference.get("breakdown") or schema_values(spec):
                values["breakdown"] = select("breakdown", PRODUCT_GROUPS)
            elif "breakdown" in item["inputSchema"].get("required", []) or spec.get("default") not in (None, *PRODUCT_GROUPS):
                                                                            
                                                                            
                return None
    elif dataset == "external.products.keywords":
        if "daily_positions" in props:
            values["daily_positions"] = True
        if "breakdown" in props and allowed("breakdown"):
            grouping = select("breakdown", ("query", "queries", "search_query", "keyword", "phrase"))
            if grouping:
                values["breakdown"] = grouping
    elif dataset == "external.seasonality.predict":
        if values.pop("month_width", None) is not True:
            return None
        values["step"] = select("step", ("month", "monthly", "months"))
        values.setdefault("date_to", str(today_msk() - timedelta(days=1)))
    elif dataset == "external.keywords.list":
        if "ordering" in values:
            sort = values.pop("ordering")
            if sort != "-frequency":
                return None
            values.update(sort_by="frequency", ascending=False)
        if "percent_products__gte" in values:
            values["min_values"] = {"percent_products": values.pop("percent_products__gte")}
        if "frequency__lte" in values:
            values["max_values"] = {"frequency": values.pop("frequency__lte")}
    if any(v is None for v in values.values()):
        return None
                                                                             
                                                                                    
    advertised = allowed("fields", array=True) if "fields" in props else []
    if advertised:
        required = {
            "external.products.top": ("id", "name", "seller", "brand", "subject"),
            "external.products.keywords": ("query", "search_query", "phrase", "keyword", "frequency", "position", "daily_positions", "dynamic", "is_advert"),
            "external.seasonality.predict": ("date", "month", "frequency", "price_per_position", "weighted_price_per_position"),
            "external.keywords.list": ("query", "search_query", "name", "keyword", "frequency"),
            "external.keywords.suggestions": ("phrase", "query", "suggestion", "frequency", "wb_count"),
        }
        extra = request.get("extra_fields") or []
        if isinstance(extra, str):
            extra = extra.split(",")
        if not isinstance(extra, list) or not all(isinstance(field,str) for field in extra):
            return None
        mapping = reference_mapping(reference, values.get("breakdown"))
        extra = [*extra, *(mapping[k] for k in extra if k in mapping)]
        wanted = [*required[dataset], *extra]
        def projected(keys):
            return list(dict.fromkeys(alias for key in keys for alias in FIELD_NAMES.get(key, (key,)) if alias in advertised))

                                                                            
                                                           
        if dataset != "external.products.top" or projected(extra):
            selected = projected(wanted)
            if selected:
                values["fields"] = selected
    return values


def arguments(item, dataset, request, reference=None):
    props = {key: resolved_property(item["inputSchema"], spec) for key, spec in _properties(item).items()}
    if not isinstance(request.get("params"), dict) or request.keys() - {"schema_name","params","max_rows","extra_fields"}:
        return None
    values = dict(request["params"])
    if _unsafe_argument(request):
        return None
    if item["name"] == NOVEMBER_REPORTS.get(dataset):
        values = november_args(item, dataset, request, props, reference)
        if values is None:
            return None
    elif dataset == "external.keywords.list" and "period" in props and not {"period","date_from","date_to"} & values.keys():
        values["period"] = 30
    if "period" in values and not parameter(props,"period"):
        if type(values["period"]) is not int or not 1<=values["period"]<=3660:
            return None
        end = today_msk()-timedelta(days=1)
        values.update(date_from=str(end-timedelta(days=values.pop("period")-1)), date_to=str(end))
    elif {"date_from","date_to"}<=values.keys() and not parameter(props,"date_from") and "period" in props:
        end = date.fromisoformat(values.pop("date_to"))
        if end!=today_msk()-timedelta(days=1):
            return None
        values["period"]=(end-date.fromisoformat(values.pop("date_from"))).days+1
    if dataset=="external.seasonality.predict" and values.get("month_width") and not parameter(props,"month_width"):
        if "monthly" in item["name"]:
            values.pop("month_width")
        elif "granularity" in props:
            values.pop("month_width")
            values["granularity"]="month"
    if comparison_request(request):
        values.update(cerebro_option(props))
    if "marketplace" in props:
        enums=props["marketplace"].get("enum") or ["wb"]
        wb=next((x for x in enums if str(x).lower() in ("wb","wildberries")),None)
        if wb is None:
            return None
        values["marketplace"]=wb
    limit=parameter(props,"max_rows") or parameter(props,"limit")
    if limit and request.get("max_rows"):
        values[limit]=request["max_rows"]
    if "extra_fields" in props and request.get("extra_fields"):
        values["extra_fields"]=request["extra_fields"]
    out={}
    for key,value in values.items():
        name=key if key in props else parameter(props,key)
        if not name:
            return None
        spec=props[name] if isinstance(props[name],dict) else {}
        types=_catalog_types(spec)
        if "array" in types and isinstance(value,str):
            value=value.split(",")
        if key in ("product_ids","seller_ids","wb_seller_ids") and isinstance(value,list):
            if not value or any(not str(v).strip().isdigit() for v in value):
                return None
            alternatives = (spec, *spec.get("anyOf", []), *spec.get("oneOf", []))
            strings = any("string" in _catalog_types(part.get("items")) for part in alternatives if isinstance(part,dict))
            value = [str(v).strip() if strings else int(v) for v in value]
        if set(types)-{"null"}=={"string"} and isinstance(value,int):
            value=str(value)
        out[name]=value
    return None if set(item["inputSchema"].get("required",[]))-out.keys() else out


def rows_from(value, keys):
    columns = None
    while isinstance(value, dict):
        if value.get("error") or value.get("isError") or value.get("success") is False:
            raise WildboxError("Wildbox сообщил об ошибке при подготовке отчёта")
        columns = value.get("columns", columns)
        if any(isinstance(value.get(k), list) for k in keys):
            break
        nested = next((value[k] for k in ("data", "table", "result", "report") if isinstance(value.get(k),dict)), None)
        if nested is None:
            break
        value = nested
    rows = value if isinstance(value, list) else next((
        value[k] for k in (*keys, "results", "result") if isinstance(value, dict) and isinstance(value.get(k), list)
    ), None)
    if rows and isinstance(rows[0], list) and isinstance(columns, list):
        names = [(technical_name(v) or v.get("key") or v.get("code") or v.get("field") or v.get("name") or v.get("title"))
                 if isinstance(v,dict) else v for v in columns]
        if all(isinstance(k,str) and k for k in names) and len(set(names)) == len(names) and all(
            isinstance(row,list) and len(row) == len(names) for row in rows
        ):
            rows = [dict(zip(names, row)) for row in rows]
    if rows is None or any(not isinstance(r,dict) for r in rows):
        raise WildboxError("Wildbox вернул неизвестный формат строк отчёта")
    return rows


def number(value):
    if isinstance(value, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", value.strip()):
        return float(value) if "." in value else int(value)
    return value


def normalize(dataset, value, request, *, vno_field=None, mapping=None, cerebro_requested=False):
                                                                       
                                                                            
    single_keys = {
        "external.products.top": ("wb_article", "nm_id", "product_id", "article", "product", "id"),
        "external.products.keywords": ("keyword", "query", "phrase", "search_query"),
        "external.seasonality.predict": ("month", "date"),
        "external.keywords.list": ("keyword", "query", "phrase", "search_query"),
        "external.keywords.suggestions": ("suggestion", "query", "phrase"),
    }
    if isinstance(value, dict):
        if value.get("error") or value.get("isError") or value.get("success") is False:
            raise WildboxError("Wildbox сообщил об ошибке при подготовке отчёта")
        containers = {"table","data","result","report","results","rows","items","products","months","queries","keywords",
                      "phrases_analyses","collector","suggestions","phrases"}
        if dataset == "external.seasonality.predict":
            containers.add("dynamic")
        if not containers.intersection(value) and any(key in value for key in single_keys.get(dataset, ())):
            value = [value]
    if dataset=="external.keywords.suggestions":
        data = value
        while isinstance(data, dict) and not data.keys() & {"phrases_analyses", "collector", "suggestions", "phrases"}:
            nested = next((data[k] for k in ("data","result","table","report") if isinstance(data.get(k),dict)), None)
            if nested is None:
                break
            data = nested
            if data.get("error") or data.get("isError") or data.get("success") is False:
                raise WildboxError("Wildbox сообщил об ошибке при подготовке отчёта")
        if isinstance(data,dict) and "phrases_analyses" not in data:
            values=data.get("suggestions",data.get("phrases"))
            if isinstance(values,list) and all(isinstance(v,(dict,str)) for v in values):
                data={**data,"phrases_analyses":[{"phrase":v} if isinstance(v,str) else v for v in values]}
        if not isinstance(data, dict) or not any(k in data for k in ("phrases_analyses","collector")):
            data = {"phrases_analyses": rows_from(value, ("rows","items","data"))}
        if isinstance(data.get("phrases_analyses"), list):
            phrases = []
            for row in data["phrases_analyses"]:
                if isinstance(row, str):
                    row = {"phrase": row}
                phrase = next((row[k] for k in ("phrase","query","suggestion","search_query","name","text")
                               if isinstance(row, dict) and isinstance(row.get(k),str) and row[k].strip()), None)
                if not phrase:
                    raise WildboxError("В ответе Wildbox нет текста поисковой подсказки")
                phrases.append({**canonical_fields(row), "phrase":phrase})
            data = {**data,"phrases_analyses":phrases}
        return {"data":data}
    if dataset=="external.seasonality.predict":
        rows=rows_from(value,("dynamic","months","rows","items","data"))
        normalized=[]
        for row in rows:
            row = canonical_fields(row)
            period=str(row.get("date") or row.get("month") or "")
            if re.fullmatch(r"\d{4}-\d{2}",period):
                period+="-01"
            if not period or "frequency" not in row:
                raise WildboxError("В ответе Wildbox нет месяца или частотности")
            normalized.append({**row,"date":period})
        return {"data":{"dynamic":normalized}}
    rows=rows_from(value,("rows","items","products","keywords","queries","data"))
    out=[]
    ids=request.get("params",{}).get("product_ids") if dataset=="external.products.top" else None
    if ids:
        try:
            ids={int(v) for v in (ids if isinstance(ids,list) else str(ids).split(","))}
        except (ValueError,TypeError):
            raise WildboxError("Нужен список артикулов WB") from None
    metrics_map = dict(mapping or {})
    if vno_field:
        metrics_map["vno"] = vno_field
    comparison = dataset == "external.products.top" and comparison_request(request)
    cerebro = cerebro_requested
    if dataset == "external.products.top":
        table = value
        while isinstance(table, dict):
            for meta in (table, table.get("meta"), table.get("params"), table.get("metadata")):
                if isinstance(meta, dict):
                    for names in ("fields", "columns"):
                        metrics_map.update(metric_fields(meta.get(names)))
                    if (mode := cerebro_active(meta)) is not None:
                        cerebro = mode
            table = next((table[k] for k in ("data","table","result","report") if isinstance(table.get(k),dict)),None)
    seen_products = set()
    for row in rows:
        if dataset == "external.products.top" and isinstance(row.get("product"), dict):
            row = {**row["product"], **row}
        if dataset == "external.products.top" and metrics_map:
            metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
            row = dict(row)
            for metric, field in metrics_map.items():
                supplied = row.get(field) if row.get(field) is not None else metrics.get(field)
                if supplied is not None:
                    row[metric] = supplied
        row = canonical_fields(row)
        if dataset=="external.products.top":
            if comparison:
                mode = cerebro_active(row)
                if row.get("cerebro_proceeds") is None and (cerebro if mode is None else mode) and row.get("proceeds") is not None:
                    row["cerebro_proceeds"] = row["proceeds"]
            nm=next((row[k] for k in FIELD_NAMES["id"] if row.get(k) is not None),None)
            if not str(nm).isdigit() or (ids and int(nm) not in ids):
                raise WildboxError("В отчёте Wildbox отсутствует запрошенный идентификатор товара")
            if int(nm) in seen_products:
                raise WildboxError("Wildbox вернул несколько строк на артикул за период")
            seen_products.add(int(nm))
            row={**row,"id":int(nm)}
            for key, field in (("seller", "wb_seller_id"), ("brand", "wb_brand_id")):
                if row.get(field) is not None:
                    row[key] = row[field]
                elif isinstance(row.get(key), dict):
                    row[key] = row[key].get(field) or row[key].get("id")
            if isinstance(row.get("subject"), dict):
                row["subject"] = row["subject"].get("name")
        elif dataset=="external.products.keywords":
            keyword=row.get("keyword")
            if isinstance(keyword,dict):
                phrase=keyword.get("name") or keyword.get("query") or keyword.get("phrase") or keyword.get("text")
            else:
                phrase=keyword or row.get("query") or row.get("search_query") or row.get("phrase") or row.get("name")
            if not isinstance(phrase,str) or not phrase.strip():
                raise WildboxError("Wildbox не передал текст поисковой фразы")
            info = {**(keyword if isinstance(keyword,dict) else {}), "name":phrase}
            info["frequency"] = number(info.get("frequency") if info.get("frequency") is not None else row.get("frequency"))
            row={**row,"keyword":info}
            if "dynamic" not in row and isinstance(row.get("daily_positions"), list):
                positions = row["daily_positions"]
                if all(isinstance(p, dict) and "position" in p for p in positions):
                    row["dynamic"] = [{**p, "position":number(p["position"])} for p in positions]
        elif dataset=="external.keywords.list":
            phrase=row.get("name") or row.get("query") or row.get("search_query") or row.get("phrase") or row.get("keyword")
            if not isinstance(phrase,str) or not phrase.strip():
                raise WildboxError("В отчёте Wildbox отсутствует текст запроса")
            row={**row,"name":phrase,"query":phrase}
        out.append(row)
    result = {**(value if isinstance(value,dict) else {}), "rows":out}
                                                                               
                                                                             
    table = value
    while isinstance(table, dict):
        for key in ("notes", "sample"):
            if result.get(key) is None and key in table:
                result[key] = table[key]
        table = next((table[k] for k in ("data","table","result","report") if isinstance(table.get(k),dict)), None)
    return result


def canonical_fields(row):
    metrics=row.get("metrics") if isinstance(row.get("metrics"),dict) else {}
    merged={**metrics,**row}
    def missing(v):
        return v is None or (isinstance(v,str) and v.strip().casefold() in ('','—','–','-','н/д','n/a'))
    for name, aliases in FIELD_NAMES.items():
        if missing(merged.get(name)):
            for alias in aliases:
                value=metrics.get(alias) if missing(merged.get(alias)) else merged[alias]
                if not missing(value):
                    merged[name]=value
                    break
    for key, value in list(merged.items()):
        metric = metric_label(key)
        if metric and missing(merged.get(metric)) and not missing(value):
            merged[metric] = value
                                                                          
                                                                        
    for field in ("proceeds", "orders", "quantity", "price", "old_price", "discount", "rating",
                  "reviews", "reviews_diff", "vno", "avg_price", "cerebro_proceeds", "lost_proceeds", "frequency", "price_per_position",
                  "weighted_price_per_position", "in_stock_percent", "wh_avg_position", "count_keywords", "sales_percent"):
        if merged.get(field) is not None:
            raw = merged[field]
            if isinstance(raw, str) and raw.strip().casefold() in ('', '—', '–', '-', 'н/д', 'n/a'):
                merged[field] = None
                continue
            if isinstance(raw,str) and re.fullmatch(r'-?(?:\d{1,3}(?:[ \xa0\u202f]\d{3})+|\d+)(?:[.,]\d+)?(?:\s*₽)?',raw.strip()):
                raw=re.sub(r'[\s₽]','',raw).replace(',','.')
            metric = number(raw)
            if type(metric) not in (int, float) or (isinstance(metric, float) and not isfinite(metric)):
                raise WildboxError(f"Wildbox вернул неверный формат показателя {field}")
            merged[field] = metric
    return merged


def native_candidates(item, dataset):
    name = item["name"]
    if name == NOVEMBER_REPORTS.get(dataset) or name in METHODS.get(dataset, ()):
        return True
    words = _words(name) - {"get","read","wb","market","analytics"}
                                                                         
    if dataset == "external.products.top":
        return {"external","products"} <= words <= {"external","products","list","stats","top","summary"}
    return False


def resolve_native(catalog, request, reference=None):
    dataset = request["schema_name"]
    exact = [item for item in catalog if item["name"] == NOVEMBER_REPORTS.get(dataset)]
    if len(exact) > 1:
        raise WildboxError("В каталоге Wildbox повторяется метод "+NOVEMBER_REPORTS[dataset])
    matches = []
    for item in exact or catalog:
        if assistant_access(item) != "market_read" or not native_candidates(item,dataset):
            continue
        try:
            inputs = arguments(item,dataset,request,reference)
        except (TypeError,ValueError,OverflowError):
            inputs = None
        if inputs is not None:
            matches.append((item["name"],inputs))
    if len(matches)==1:
        return matches[0]
    if matches:
        raise WildboxError("Несколько методов Wildbox соответствуют отчёту "+dataset)
    raise WildboxError("В каталоге Wildbox нет совместимого отчёта "+dataset+" для выбранных параметров")
