"""Private, workspace-bound inventory and dated read checks for Wildbox."""
import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from . import market, vault
from .wildbox_mcp import Client, WildboxError, WildboxHTTPError, WildboxNetworkError, MARKET_READS, V2_MARKET_READS

ACCESS = {"market_read": "Рыночный отчёт доступен для вызова",
          "changes": "Операция изменения. Вызов из аналитики закрыт",
          "cabinet_scope": "Требуется отдельная привязка кабинета Wildbox",
          "unverified": "Совместимость метода с аналитикой пока не подтверждена"}
RESULT = {"ok": "Получен ответ", "empty": "Получен пустой результат", "denied": "Wildbox отклонил доступ",
          "limit": "Достигнут лимит Wildbox", "network": "Нет ответа по сети", "rejected": "Запрос отклонён или ответ не распознан"}
PURPOSE = {
    "get_tool_reference": "Справочник полей и группировок метода. Сервис использует его при подготовке рыночных отчётов. В помощнике откройте wildbox_help для нужного отчёта.",
    "get_market_sales": "Показатели продаж на рынке WB за период. Можно отобрать артикулы, продавцов, выдачу или связанные товары.",
    "get_market_product_queries": "Поисковые запросы выбранного артикула WB за период.",
    "get_market_seasonality": "Динамика по поисковому запросу между двумя датами с выбором шага.",
    "seo_keywords": "Текущие SEO-запросы для выбранных артикулов и фильтров.",
    "seo_suggestions": "Поисковые подсказки для заданной фразы.",
    "get_external_analytics": "Запрашивает внешний рыночный отчёт по выбранной схеме и фильтрам.",
    "get_external_trends": "Возвращает динамику показателей внешней аналитики.",
    "get_article_dynamics": "Показывает динамику показателей товара.",
    "get_article_frequency": "Возвращает данные частотности по артикулу.",
    "get_seller_dynamics": "Показывает динамику показателей продавца.",
    "get_subjects_grouped": "Возвращает предметы с группировкой.",
    "list_external_catalog": "Перечисляет элементы внешнего каталога.",
    "list_sources": "Перечисляет источники данных.",
    "find_bloggers_for_subject": "Подбирает блогеров по предмету товара.",
    "search_bloggers": "Ищет блогеров по заданным условиям.",
    "suggest_bloggers": "Предлагает подходящих блогеров.",
    "count_bloggers": "Считает блогеров в выборке.", "count_posts": "Считает публикации в выборке.",
    "search_posts": "Ищет публикации.", "bloggers_posts": "Возвращает публикации блогеров.",
    "get_blogger_card": "Возвращает карточку блогера.", "bloggers_card": "Возвращает карточку блогера.",
    "get_blogger_scorecard": "Возвращает показатели блогера.", "get_blogger_subjects": "Перечисляет предметы по блогеру.",
    "get_blogger_top_posts": "Возвращает ведущие публикации блогера.", "bloggers_ids": "Возвращает идентификаторы блогеров.",
}


def purpose(item):
                                                                              
                                                                                 
    description = item.get("description")
    if isinstance(description, str):
        first = next((p.strip() for p in description.splitlines() if p.strip()), "")
        first = re.split(r"(?i)\b(?:например|пример|e\.g\.|examples?)\b", first)[0].strip()
        if len(first) > 600:
            first = re.split(r"(?<=[.!?])\s", first, maxsplit=1)[0]
        if (first and len(first) <= 600 and not re.search(
                r"(?i)https?[:/]|www\.|[@<>={}\x00-\x1f]|[\w./+-]{38,}|\d{6,}|"
                r"(?:password|bearer|api.key|token|токен|пароль)\s*[:=]|(?:\+?\d[\s()-]*){8}", first)):
            return first
    return PURPOSE.get(item.get("name"), "Wildbox не передал краткое описание, пригодное для справочника.")


def connection(c, ws):
    row = c.execute("""SELECT kind,enc FROM workspace_secrets WHERE workspace_id=%s
        AND (kind IN ('wildbox_assistant_mcp','wildbox_mcp','wildbox_pending') OR (kind='wildbox' AND %s))
        ORDER BY CASE kind WHEN 'wildbox_assistant_mcp' THEN 0 WHEN 'wildbox_mcp' THEN 1
                 WHEN 'wildbox' THEN 2 ELSE 3 END LIMIT 1""", (ws, market.ALLOW_LEGACY_KEY)).fetchone()
    if not row:
        raise HTTPException(409, "У кабинета нет сохранённого подключения Wildbox")
    return row


def _identity(link):
    return hashlib.sha256(link["kind"].encode() + bytes(link["enc"])).hexdigest()


def _token(link):
    value = vault.decrypt(bytes(link["enc"]))
    return json.loads(value)["link"] if link["kind"] == "wildbox_pending" else value


def _lock(c, ws):
    if not c.execute("SELECT pg_try_advisory_xact_lock(172100,%s) AS ok", (ws,)).fetchone()["ok"]:
        raise HTTPException(409, "Проверка Wildbox уже выполняется. Откройте сохранённый справочник чуть позже")


def saved(c, ws, link):
    return c.execute("""SELECT revision::text,discovered_at,catalog,checks FROM wildbox_method_guides
        WHERE workspace_id=%s AND connection_id=%s""", (ws, _identity(link))).fetchone()


def refresh(c, ws):
    _lock(c, ws)
    link = connection(c, ws)
    before = saved(c, ws, link)
    try:
        catalog = Client(_token(link)).catalog_file(guide=True)
    except WildboxError as exc:
        raise HTTPException(502, str(exc)) from None
    catalog["source"] = link["kind"]
                                                                                       
    previous = {x["name"]: x for x in before["catalog"]["tools"]} if before else {}
    checks = {x["name"]: before["checks"][x["name"]] for x in catalog["tools"]
              if x == previous.get(x["name"]) and x["name"] in before["checks"]}
    c.execute("SELECT id FROM workspaces WHERE id=%s FOR UPDATE", (ws,))
    if _identity(connection(c, ws)) != _identity(link):
        raise HTTPException(409, "Подключение изменилось во время чтения каталога")
    c.execute("""INSERT INTO wildbox_method_guides(workspace_id,connection_id,revision,catalog,checks)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT (workspace_id) DO UPDATE SET connection_id=EXCLUDED.connection_id,
        revision=EXCLUDED.revision,catalog=EXCLUDED.catalog,checks=EXCLUDED.checks,discovered_at=now()""",
              (ws, _identity(link), uuid4(), json.dumps(catalog), json.dumps(checks)))
    snapshot = saved(c, ws, link)
    c.commit()
    return snapshot


def fields(row):
    return (row.get("input") or {}).get("fields", [])


def sample(row):
    """Small market read, without inventing real product/cabinet identifiers."""
    spec = row.get("input")
    if row["stometric"] != "market_read" or not spec or spec.get("omitted"):
        return None
    props = {f["name"]: f for f in fields(row)}
    if row.get("call_as") == "get_external_analytics":
        args = {"schema_name": "external.products.top", "params": {"wb_search": "сироп для кофе", "period": 1}}
        if props.keys() & {"max_rows", "maxRows"}:
            args["max_rows"] = 1
        return args
    args = {}
    for key, f in props.items():
        if key in ("limit", "max_rows") and "integer" in f["types"]:
            args[key] = 1
        elif f["required"] is not False:
            return None
    return args


def plan(snap):
    pending = snap["catalog"]["source"] == "wildbox_pending"
    return {"revision": snap["revision"], "total": snap["catalog"]["total"], "pending": pending, "methods": [
        {"name": r["name"], "fields": fields(r), "sample": sample(r), "last": snap["checks"].get(r["name"])}
        for r in snap["catalog"]["tools"] if r["stometric"] == "market_read" and not pending]}


def check(c, ws, revision, method, attempt, args):
    _lock(c, ws)
    link = connection(c, ws)
    snap = saved(c, ws, link)
    if not snap or str(revision) != snap["revision"]:
        raise HTTPException(409, "Каталог изменился. Загрузите список заново")
    row = next((r for r in snap["catalog"]["tools"] if r["name"] == method), None)
    if not row or row["stometric"] != "market_read" or link["kind"] == "wildbox_pending":
        raise HTTPException(403, "Этот метод недоступен для проверки из аналитики")
    last = snap["checks"].get(method, {})
    if last.get("attempt") == str(attempt):
        return last
    if args is None:
        args = sample(row)
    if args is None or len(json.dumps(args)) > 16000 or args.keys() & {"tok", "tool", "self"}:
        raise HTTPException(400, "Нужны параметры отчёта по описанию метода")
    try:
        result = market._call(_token(link), row.get("call_as", method), **args)
        if result is None or isinstance(result, dict) and (result.get("error") or result.get("isError")):
            status = "rejected"
        elif result in ([], {}) or isinstance(result, dict) and result.get("rows") == []:
            status = "empty"
        else:
            status = "ok"
        http = None
    except WildboxHTTPError as exc:
        http = exc.status
        status = "limit" if http == 429 else "denied" if http in (401, 403) else "rejected"
    except WildboxNetworkError:
        status, http = "network", None
    except WildboxError:
        status, http = "rejected", None
    receipt = {"status": status, "http": http, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "attempt": str(attempt)}
    c.execute("SELECT id FROM workspaces WHERE id=%s FOR UPDATE", (ws,))
    if _identity(connection(c, ws)) != _identity(link):
        raise HTTPException(409, "Подключение изменилось во время проверки")
    c.execute("""UPDATE wildbox_method_guides SET checks=checks || jsonb_build_object(%s::text,%s::jsonb)
                 WHERE workspace_id=%s AND revision=%s""", (method, json.dumps(receipt), ws, revision))
    c.commit()
    return receipt


def document(snap):
    cat, checks = snap["catalog"], snap["checks"]
    counts = {status: sum(x["status"] == status for x in checks.values()) for status in RESULT}
    source = {"wildbox_assistant_mcp": "персональная ссылка для помощников", "wildbox_mcp": "проверенная персональная ссылка",
              "wildbox": "сохранённый API-ключ", "wildbox_pending": "ссылка, ожидающая проверки"}[cat["source"]]
    lines = ["Методы Wildbox MCP", f"Каталог получен {snap['discovered_at']}", f"Подключение: {source}.",
             f"Объявлено методов: {cat['total']}. В справочнике: {len(cat['tools'])}. Пропущено имён: {cat['omitted']}.",
             f"Рыночных методов по каталогу: {cat['access_counts'].get('market_read', 0)}. "
             f"Получен ответ: {counts['ok']}. Получен пустой результат: {counts['empty']}. "
             f"С ошибкой: {len(checks) - counts['ok'] - counts['empty']}.",
             "Проверка подтверждает ответ на конкретный запрос. Пустой результат отмечается отдельно."]
    if cat["source"] == "wildbox_pending":
        lines.append("Ссылка ожидает подключения. Доступно только описание каталога.")
    known = {r.get("call_as", r["name"]) for r in cat["tools"]}
    missing = sorted((MARKET_READS | V2_MARKET_READS) - known)
    if missing:
        lines.extend(["", "Из известных платформе методов в этой выгрузке отсутствуют:", ", ".join(missing)])
    for row in sorted(cat["tools"], key=lambda r: r["name"]):
        method = row["name"]
        lines.extend(["", method, row["purpose"], ACCESS[row["stometric"]]])
        if row.get("call_as"):
            lines.append("Вызов из 100MC: " + row["call_as"] + " (schema_name, params; дополнительно max_rows, extra_fields по контракту).")
        for key, label in (("input", "Вход"), ("output", "Выход")):
            schema = row.get(key)
            if schema is None:
                lines.append(label + ": поля не описаны.")
                continue
            specs = []
            for f in schema["fields"]:
                typ = "/".join(f["types"]) or "тип не указан"
                if f.get("item_types"):
                    typ += " [" + "/".join(f["item_types"]) + "]"
                requirement = {True: ", обязательно", False: "", None: ", обязательность неизвестна"}[f["required"]]
                specs.append(f["name"] + " (" + typ + requirement + ")")
            lines.append(label + ": " + (", ".join(specs) or "поля не перечислены") + ".")
            if schema["omitted"]:
                lines.append(f"Пропущено технических имён полей: {schema['omitted']}.")
        last = checks.get(method)
        if last:
            lines.append(f"Проверка: {RESULT[last['status']]} · {last['at']}" + (f" · HTTP {last['http']}" if last.get("http") else ""))
        elif row["stometric"] == "market_read" and sample(row) is None:
            lines.append("Проверки вызовом ещё нет. Укажите параметры отчёта.")
        else:
            lines.append("Проверки вызовом ещё нет.")
    return "\n".join(lines) + "\n"
