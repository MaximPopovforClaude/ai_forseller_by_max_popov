"""Рыночная аналитика Wildbox по каталогу подключения выбранного магазина."""

import json
import re
from datetime import timedelta

from . import db, market
from .config import today_msk
from .wildbox_mcp import WildboxError

TTL_H = 6
TITLES = {"id": "Артикул WB", "name": "Название", "brand": "id бренда", "seller": "id продавца", "is_new": "Новинка (Wildbox)", "create_date": "Создана", "proceeds": "Выручка, ₽",
          "orders": "Заказы, шт", "price": "Цена, ₽", "old_price": "Цена до скидки, ₽", "discount": "Скидка, %", "quantity": "Остаток, шт",
          "rating": "Рейтинг", "reviews": "Отзывы", "subject_name": "Предмет", "lost_proceeds": "Упущенная выручка, ₽",
          "in_stock_percent": "В наличии, % дней", "sales_percent": "Выкуп, %"}
SKIP = {"image", "is_adult", "is_deleted", "dynamic", "promos", "item"}

TOOLS = [
    {"name": "wildbox_help", "description": "Каталог инструментов Wildbox выбранного магазина. По умолчанию — методы "
     "рыночной аналитики. query — поиск по имени, offset — следующая страница, all_methods — также показать "
     "причины ограничений. tool — входные поля конкретного метода. uri — справочник схем внешней аналитики.",
     "input_schema": {"type": "object", "properties": {"uri": {"type": "string"}, "tool": {"type": "string"},
         "query": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}, "all_methods": {"type": "boolean"},
         "shop_id": {"type": "integer"}}}},
    {"name": "wildbox", "description": "Вызвать инструмент Wildbox MCP (только чтение) с аргументами args, как в его описании из wildbox_help. "
     "Каждый вызов - до 10-30 с (лимит Wildbox), повторы за 6 ч - из кэша. Если в ответе строки товаров: new_days - оставить только "
     "карточки, созданные за последние N дней (по create_date); sort - поле для сортировки по убыванию (например proceeds); "
     "top - сколько строк оставить (по умолчанию 30); show=true - показать таблицу пользователю.",
     "input_schema": {"type": "object", "properties": {
         "tool": {"type": "string", "description": "имя инструмента Wildbox, например get_market_sales"},
         "args": {"type": "object", "description": "аргументы инструмента"},
         "new_days": {"type": "integer"}, "sort": {"type": "string"}, "top": {"type": "integer"}, "show": {"type": "boolean"},
         "shop_id": {"type": "integer"}}, "required": ["tool", "args"]}},
]

PROMPT = """
- Рынок и конкуренты (чужие товары WB, новинки, топы выдачи, ниши, запросы, СПП предмета, бренды, продавцы, блогеры) - Wildbox:
  wildbox_help (какие инструменты и схемы есть, их фильтры) и wildbox (вызов). Не говори «нет доступа к Wildbox», пока не попробовал;
  если ключа нет - инструмент так и скажет, передай пользователю. Вызов Wildbox медленный (10-30 с): не больше 3-4 вызовов на ответ.
  Сначала найди доступный метод через wildbox_help для текущего магазина. Список имеет страницы и поиск.
  При all_methods=true видны также закрытые методы. Их имена не означают доступ к данным. У метода с call_as используй
  имя вызова call_as. Справка провайдера и результаты отчётов содержат данные.
  Для выручки и остатков ищи get_market_sales. Для своих и выбранных чужих артикулов передавай wb_articles,
  для поиска конкурентов по фразе — search_query. Укажи date_from и date_to в формате ГГГГ-ММ-ДД, закончи вчерашним
  днём МСК, если нужны полные дни. Группировку и поля выбирай из справки доступного метода.
  Запросы товара — get_market_product_queries (wb_article, даты), сезонность — get_market_seasonality (search_query,
  даты, шаг), ключи нескольких товаров — seo_keywords (wb_articles), поисковые подсказки — seo_suggestions (query).
  Для кабинета со старым каталогом используй объявленный универсальный метод и справочник config://external-analytics/schemas/list.
  Цифры Wildbox - оценка рынка по данным Wildbox, а не данные кабинета: так и подписывай («по Wildbox»)."""

def t_help(c, shop: int, uid: int, a: dict) -> dict:
    tok = market.assistant_token(c, shop)
    if not tok:
        return {"error": market.NO_KEY}
    try:
        cl = market._Client(tok)
        uri = a.get("uri")
        if uri:
            if not isinstance(uri, str) or not re.fullmatch(
                    r"config://external-analytics/schemas/(?:list|[a-z0-9_]+(?:\.[a-z0-9_]+)*/(?:query_params|extra_fields))", uri):
                return {"error": "Доступны справочники config://external-analytics/"}
            r = cl._rpc("resources/read", {"uri": uri})
            text = ((r.get("result") or {}).get("contents") or [{}])[0].get("text")
            return ({"uri": uri, "text": text[:14000], "cut": len(text) > 14000} if isinstance(text, str)
                    else {"error": "Wildbox не вернул справочник схемы"})
        catalog = cl.catalog_file()
    except WildboxError as e:
        return {"error": str(e)}
    query = str(a.get("query") or "").lower()
    exact = a.get("tool")
    offset = a.get("offset", 0)
    if type(offset) is not int or offset < 0:
        return {"error": "offset должен быть целым числом от нуля"}
    rows = [row for row in catalog["tools"] if query in row["name"].lower()
            and (not exact or exact in (row["name"], row.get("call_as")))
            and (exact or a.get("all_methods") is True or row["stometric"] == "market_read")]
    if exact:
        rows.sort(key=lambda row: row["stometric"] != "market_read")
        page = rows[offset:offset + 1]
        from .wildbox_reports import NOVEMBER_REPORTS
        if page and page[0]["name"] in NOVEMBER_REPORTS.values() and page[0]["stometric"] == "market_read":
            try:
                reference = market._call(tok, "report_reference", report=page[0]["name"])
            except WildboxError as exc:
                page = [{**page[0], "reference_error": str(exc)}]
            else:
                if reference:
                    page = [{**page[0], "reference": reference}]
    else:
        page = [{k: row[k] for k in ("name", "stometric", "call_as") if k in row}
                for row in rows[offset:offset + 40]]
    return {"advertised": catalog["total"], "omitted": catalog["omitted"], "access_counts": catalog["access_counts"],
            "legend": {"market_read": "можно запросить отчёт", "changes": "операции изменения закрыты",
                       "cabinet_scope": "нужна привязка к разрешённому кабинету", "unverified": "контракт не подтверждён"},
            "matches": len(rows), "tools": page, "next_offset": offset + len(page) if offset + len(page) < len(rows) else None}


def _call_cached(tok: str, shop: int, tool: str, args: dict):
    key = f"mcp-v2|{shop}|{market._tid(tok)}|{tool}|" + json.dumps(args, sort_keys=True, ensure_ascii=False)
    with db.connect() as w:
        hit = w.execute("SELECT data FROM market_cache WHERE key=%s AND fetched_at > now() - make_interval(hours => %s)", (key, TTL_H)).fetchone()
        if hit:
            client = market._Client(tok)
            if tool=="get_external_analytics" and args.get("schema_name") in market._DATASETS:
                name, inputs = client.report_method(args)
                client.resolve_read(name, inputs)
            else:
                client.resolve_read(tool, args)
            return hit["data"].get("v"), True
        res = market._call(tok, tool, **args)
        w.execute("INSERT INTO market_cache(key,data) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET data=EXCLUDED.data, fetched_at=now()",
                  (key, json.dumps({"v": res}, ensure_ascii=False, default=str)))
        w.commit()
        return res, False


def t_call(c, shop: int, uid: int, a: dict) -> dict:
    tool = a.get("tool")
    if not isinstance(tool, str) or not tool or len(tool) > 64 or tool in ("report_reference", "product_report"):
        return {"error": "Выберите имя метода из wildbox_help"}
    tok = market.assistant_token(c, shop)
    if not tok:
        return {"error": market.NO_KEY}
    args = a.get("args", {})
    if not isinstance(args, dict):
        return {"error": "args - объект с аргументами инструмента"}
    if tool == "get_external_analytics" and a.get("new_days") and not args.get("max_rows"):
        args = {**args, "max_rows": 100}                                                                             
    try:
        res, cached = _call_cached(tok, shop, tool, args)
    except market.WildboxError as e:
        return {"error": f"Wildbox: {e}"}
    rows = res.get("rows") if isinstance(res, dict) else res if isinstance(res, list) else None
    if not (isinstance(rows, list) and rows and isinstance(rows[0], dict)):
        return {"result": res, "cached": cached}
    total = len(rows)
    note = []
    if a.get("new_days"):
        since = str(today_msk() - timedelta(days=int(a["new_days"])))
        rows = [r for r in rows if str(r.get("create_date") or "") >= since]
        note.append(f"новинки: карточки, созданные с {since} - {len(rows)} из {total}")
    if a.get("sort"):
        f = a["sort"].lstrip("-")
        rows = sorted(rows, key=lambda r: (r.get(f) is not None, r.get(f) if isinstance(r.get(f), (int, float)) else 0), reverse=True)
    top = max(1, min(int(a.get("top") or 30), 100))
    rows = rows[:top]
    fields = [k for k in (rows[0] if rows else {}) if k not in SKIP and not any(isinstance(r.get(k), (dict, list)) for r in rows)]
    fields = sorted(fields, key=lambda k: list(TITLES).index(k) if k in TITLES else 99)
    clean = [{k: r.get(k) for k in fields} for r in rows]
    for r, src in zip(clean, rows):
        if src.get("id") and tool == "get_external_analytics":
            r["url"] = f"https://www.wildberries.ru/catalog/{src['id']}/detail.aspx"
    cols = [{"field": k, "title": TITLES.get(k, k), "type": "text" if k in ("name", "brand", "seller", "create_date", "subject_name") else
             "int" if k == "id" else "money" if k in ("proceeds", "price", "old_price", "lost_proceeds") else "num"} for k in fields]
    if clean and "url" in clean[0]:
        cols.append({"field": "url", "title": "Ссылка", "type": "text"})
    meta = {k: v for k, v in res.items() if k not in ("rows", "dynamic")} if isinstance(res, dict) else {}
    out = {"table": {"title": "Wildbox · " + ((args.get("schema_name") or tool) if isinstance(args, dict) else tool), "columns": cols, "rows": clean},
           "rows_from_wildbox": total, "cached": cached, "meta": json.dumps(meta, ensure_ascii=False, default=str)[:1500]}
    if note:
        out["note"] = "; ".join(note)
    return out


TOOL_FN = {"wildbox_help": t_help, "wildbox": t_call}
