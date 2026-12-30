"""Self-hosted application component."""

import hashlib
import json
from math import isfinite
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import db
from .config import today_msk
from .wildbox_mcp import CatalogMismatch, Client as _Client, GAP_S, WildboxError, WildboxHTTPError

from .wildbox_reports import METHODS as _DATASETS

ALLOW_LEGACY_KEY = False
LOCK = 7720190
FIELDS = ("proceeds,cerebro_proceeds,vno,avg_price,orders,price,old_price,discount,quantity,rating,reviews,reviews_diff,lost_proceeds,in_stock_percent,"
          "wh_avg_position,count_keywords,sales_percent,promos")
SNAP_FIELDS = "proceeds,orders,price,old_price,discount,quantity,rating,reviews,promos"


NO_KEY = "Wildbox не подключён к кабинету: «Настройки аккаунта» → «Wildbox» → укажите API-ключ и персональную ссылку MCP v2."


def ws_token(c, ws_id: int) -> str | None:
    from . import vault
                                                                               
    r = c.execute("""SELECT coalesce(link.enc, CASE WHEN %s THEN api.enc END) enc FROM workspace_secrets api
                     LEFT JOIN workspace_secrets link ON link.workspace_id=api.workspace_id AND link.kind='wildbox_mcp'
                     WHERE api.workspace_id=%s AND api.kind='wildbox'""", (ALLOW_LEGACY_KEY, ws_id)).fetchone()
    return vault.decrypt(bytes(r["enc"])) if r and r["enc"] is not None else None


def shop_token(c, shop: int) -> str | None:
    r = c.execute("SELECT workspace_id FROM accounts WHERE id=%s", (shop,)).fetchone()
    return ws_token(c, r["workspace_id"]) if r and r["workspace_id"] else None


def assistant_token(c, shop: int) -> str | None:
    """Verified market connection for this shop, including accounts with native reports."""
    from . import vault
    row = c.execute("""SELECT a.workspace_id, s.enc FROM accounts a
                       LEFT JOIN workspace_secrets s ON s.workspace_id=a.workspace_id AND s.kind='wildbox_assistant_mcp'
                       WHERE a.id=%s""", (shop,)).fetchone()
    if not row:
        return None
    if row["enc"] is None:
        return ws_token(c, row["workspace_id"])
    return vault.decrypt(bytes(row["enc"]))


def report_token(c, shop: int):
    """Prefer the working report link while a replacement is being checked."""
    from . import vault
    row = c.execute("""SELECT s.enc FROM accounts a JOIN workspace_secrets s ON s.workspace_id=a.workspace_id
                       WHERE a.id=%s AND s.kind IN ('wildbox_mcp','wildbox_assistant_mcp')
                       ORDER BY (s.kind='wildbox_mcp') DESC LIMIT 1""", (shop,)).fetchone()
    return vault.decrypt(bytes(row["enc"])) if row else shop_token(c,shop)


def _tid(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()[:16]


def check_token(tok: str) -> str | None:
    """Проверка ключа без траты лимита: рукопожатие и список инструментов. None — ок, иначе текст ошибки."""
    try:
        cl = _Client(tok)
        items = list(cl.tools())
        from .wildbox_reports import NOVEMBER_REPORTS, resolve_native
        request = {"schema_name":"external.products.top", "params":{"product_ids":"1","period":1}, "max_rows":1}
        if any(item["name"] == NOVEMBER_REPORTS["external.products.top"] for item in items):
                                                                 
            exact = [item for item in items if item["name"] == NOVEMBER_REPORTS["external.products.top"]]
            from .wildbox_mcp import assistant_access
            if len(exact) != 1:
                raise CatalogMismatch("ambiguous", items)
            if (assistant_access(exact[0]) != "market_read"
                    or not {"date_from", "date_to", "wb_articles"} <= exact[0]["inputSchema"]["properties"].keys()
                    or set(exact[0]["inputSchema"].get("required", [])) - {"date_from", "date_to", "wb_articles", "breakdown", "fields", "limit"}):
                raise CatalogMismatch("contract", items)
        else:
            try:
                cl.analytics_tool(items)
            except CatalogMismatch as original:
                try:
                    resolve_native(items, request)
                except WildboxError:
                    raise original
        return None
    except WildboxHTTPError as e:
        if e.status in (401, 403):
            return "Wildbox отклонил доступ. Проверьте ссылку MCP v2 и доступ к MCP в тарифе"
        return str(e)
    except CatalogMismatch:
        raise
    except WildboxError as e:
        return str(e)


def _call(tok: str, tool: str, **args):
    """Один вызов Wildbox с общей очередью на все процессы сервиса (≥10 с между вызовами одного ключа)."""
    tid = _tid(tok)
    lock = LOCK + int(tid[:6], 16)
    with db.connect(autocommit=True) as c:
        c.execute("SELECT pg_advisory_lock(%s)", (lock,))
        try:
            r = c.execute("SELECT value FROM app_settings WHERE key=%s", ("wildbox_last:" + tid,)).fetchone()
            wait = GAP_S - (time.time() - float(r["value"])) if r else 0
            if wait > 0:
                time.sleep(wait)
            try:
                client = _Client(tok)
                if tool == "report_reference" and set(args) == {"report"}:
                    return client.report_reference(args["report"])
                if tool in ("product_report","get_external_analytics") and args.get("schema_name") in _DATASETS:
                    return client.product_report(args)
                return client.call(tool, **args)
            finally:
                c.execute("INSERT INTO app_settings(key,value) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                          ("wildbox_last:" + tid, json.dumps(time.time())))
        finally:
            c.execute("SELECT pg_advisory_unlock(%s)", (lock,))


_BG = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wildbox")                                                                 
_BG_KEYS: set = set()
_BG_LOCK = threading.Lock()


def _has_metrics(row):
    return any(row.get(k) is not None for k in FIELDS.split(",") if k!="promos")


def _vno(row, carried):
    if row.get("vno") is not None:
        return row["vno"], "saved" if "vno" in carried else "wildbox"
                                                                          
                                                                        
    n, price = row.get("reviews_diff"), row.get("avg_price")
    if (not {"reviews_diff","avg_price"}.intersection(carried)
            and type(n) in (float,int) and isfinite(n) and n>=0 and int(n)==n
            and type(price) in (float,int) and price>0 and isfinite(n*price)):
        return n*price, "estimate"
    return None, None


def _missing_products(part, rows):
                                                                            
                                                                               
    have_vno = any(_vno(r, ())[0] is not None for r in rows)
    have_cerebro = any(r.get("cerebro_proceeds") is not None for r in rows)
    got = {int(r["id"]) for r in rows if _has_metrics(r)
           and (not have_vno or _vno(r, ())[0] is not None)
           and (not have_cerebro or r.get("cerebro_proceeds") is not None)}
    return [nm for nm in part if nm not in got]


def _bg_fetch(tok, params, fields, ttl_h, max_rows, key):
    try:
        with db.connect() as c:
            claimed = c.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS ok",(key,)).fetchone()
            if claimed['ok']:
                result=products(c, tok, params, fields, ttl_h, max_rows)
                                                                                  
                                                                                    
                if fields==FIELDS and isinstance(params.get("product_ids"),str) and "," in params["product_ids"]:
                    part=[int(x) for x in params["product_ids"].split(",")]
                    for missing in _missing_products(part,result["rows"]):
                        products(c,tok,{**params,"product_ids":str(missing)},fields,ttl_h,max_rows,background=True)
    except Exception as exc:
        if isinstance(exc,WildboxHTTPError):
            message = f"Wildbox вернул HTTP {exc.status}."
        elif isinstance(exc,WildboxError):
            message = str(exc)
        else:
            message = "Не удалось загрузить и сохранить отчёт Wildbox."
        with db.connect() as c:
            c.execute("""INSERT INTO market_cache(key,data) VALUES (%s,%s) ON CONFLICT(key)
                         DO UPDATE SET data=EXCLUDED.data,fetched_at=now()""",
                      ("failure|"+key,json.dumps({"error":message})))
            c.commit()
    finally:
        with _BG_LOCK:
            _BG_KEYS.discard(key)


def products(c, tok: str, params: dict, fields: str, ttl_h: float, max_rows: int = 20, background: bool = False) -> dict:
    """background — для запросов сайта: нет свежего — отдаём прошлое (или пусто) с pending и грузим фоном."""
    if type(params.get("period")) is int and 1 <= params["period"] <= 3660 and not {"date_from", "date_to"}.intersection(params):
                                                                                     
        end = today_msk() - timedelta(days=1)
        params = dict(params)
        start = end - timedelta(days=params.pop("period") - 1)
        params.update(date_from=start.isoformat(), date_to=end.isoformat())
    version = "top-v7" if "cerebro_proceeds" in fields.split(",") else "top-v6"
    key = f"{version}|{_tid(tok)}|{max_rows}|" + json.dumps(params, sort_keys=True) + "|" + fields
    hit = c.execute("SELECT data, fetched_at > now() - make_interval(secs => %s) fresh FROM market_cache WHERE key=%s",
                    (ttl_h * 3600, key)).fetchone()
    if hit and hit["fresh"]:
        return hit["data"]
    if background:
        failure = c.execute("SELECT data FROM market_cache WHERE key=%s AND fetched_at>now()-interval '5 minutes'",
                            ("failure|"+key,)).fetchone()
        if failure:
            return {**(hit["data"] if hit else {"rows":[]}), "error":failure["data"]["error"],"stale":bool(hit)}
        with _BG_LOCK:
            go = key not in _BG_KEYS
            _BG_KEYS.add(key)
        if go:
            _BG.submit(_bg_fetch, tok, params, fields, ttl_h, max_rows, key)
        return {**(hit["data"] if hit else {"rows": [], "notes": None}), "pending": True}
    res = _call(tok, "product_report", schema_name="external.products.top", extra_fields=fields, params=params, max_rows=max_rows)
    if not isinstance(res, dict) or not isinstance(res.get("rows"), list):
        raise WildboxError("Wildbox не вернул таблицу товаров")
    rows = [{k: v for k, v in r.items() if k != "dynamic"} for r in res["rows"][:max_rows]]
    data = {"rows": rows, "notes": (res or {}).get("notes"), "sample": (res or {}).get("sample")}
    c.execute("INSERT INTO market_cache(key,data) VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET data=EXCLUDED.data, fetched_at=now()",
              (key, json.dumps(data, ensure_ascii=False, default=str)))
    if params.get('product_ids') and params.get('date_from') and params.get('date_to'):
        start=date.fromisoformat(params['date_from'])
        end=_actual_day(data['notes'],date.fromisoformat(params['date_to']))
        for row in rows:
            if start<=end and _has_metrics(row):
                c.execute("""INSERT INTO market_product_reports(connection_id,nm_id,date_from,date_to,fetched_at,data)
                    VALUES(%s,%s,%s,%s,clock_timestamp(),jsonb_strip_nulls(%s::jsonb))
                    ON CONFLICT(connection_id,nm_id,date_from,date_to) DO UPDATE SET
                    carried_fields=ARRAY(SELECT jsonb_object_keys(market_product_reports.data)
                                         EXCEPT SELECT jsonb_object_keys(excluded.data)),
                    data=market_product_reports.data || excluded.data,fetched_at=excluded.fetched_at
                    WHERE market_product_reports.fetched_at<=excluded.fetched_at""",
                    (_tid(tok),row['id'],start,end,json.dumps(row,ensure_ascii=False,default=str)))
    c.commit()
    return data


def _wb_url(nm: int) -> str:
    return f"https://www.wildberries.ru/catalog/{nm}/detail.aspx"


def compare(c, shop: int, nm: int, period: int = 30, date_from=None, date_to=None) -> dict:
    """Наш артикул + его конкуренты: метрики Wildbox за period дней + наши фактические цифры за те же дни (из API WB)."""
    comps = c.execute("""SELECT k.comp_nm_id, k.note, k.created_at, coalesce(u.name, u.email) who FROM competitors k
                         LEFT JOIN users u ON u.id=k.added_by WHERE k.account_id=%s AND k.nm_id=%s ORDER BY k.created_at""",
                      (shop, nm)).fetchall()
    ids = [nm] + [r["comp_nm_id"] for r in comps]
    last_complete = today_msk() - timedelta(days=1)
    requested_end = date_to or last_complete
    start = date_from or requested_end - timedelta(days=period-1)
    end = min(requested_end, last_complete)
    period = max(0, (end-start).days+1)
    notice = None
    if not period:
        notice = "В выбранном периоде ещё нет завершённых дней по Москве."
    elif end < requested_end:
        notice = f"Сравнение за завершённые дни с {start:%d.%m.%Y} по {end:%d.%m.%Y} включительно."
    rows, notes, err, pending = {}, None, None, False
    waiting, failed, received = set(), set(), set()
    tok = report_token(c, shop)
    if tok and period:
        dates = {"date_from":start.isoformat(),"date_to":end.isoformat()}

        def read_part(part):
            nonlocal err, notes, pending
            res=products(c,tok,{"product_ids":",".join(map(str,part)),**dates},FIELDS,ttl_h=6,background=True)
            err=res.get('error') or err
            notes=res.get('notes') or notes
            pending=pending or bool(res.get('pending'))
            if res.get('pending'):
                waiting.update(part)
            if res.get('error'):
                failed.update(part)
            for row in res['rows']:
                if _has_metrics(row):
                    article=int(row['id'])
                    rows[article]=row
                    if not res.get('pending') and not res.get('error'):
                        received.add(article)
            return res

        try:
            for i in range(0,len(ids),20):
                part=ids[i:i+20]
                res=read_part(part)
                                                                              
                                                                                
                if len(part)>1 and not res.get('pending') and not res.get('error'):
                    for nm_id in _missing_products(part,res['rows']):
                        read_part([nm_id])
        except WildboxError as e:
            err=str(e)
    elif not tok and period:
        err = NO_KEY
    reports = {}
    if tok and period:
        for report in c.execute("""SELECT DISTINCT ON(nm_id) nm_id,data,date_from,date_to,fetched_at,carried_fields
            FROM market_product_reports WHERE connection_id=%s AND nm_id=ANY(%s)
            ORDER BY nm_id,(date_from=%s AND date_to=%s) DESC,
                (date_from=%s AND date_to<=%s) DESC, fetched_at DESC""",(_tid(tok),ids,start,end,start,end)):
            key=report['nm_id']
            reports[key]=report
            rows[key]=report['data']
    mine = c.execute("""SELECT sum((data->>'orders')::numeric) orders, sum((data->>'orders_sum_spp')::numeric) proceeds_spp,
                               sum((data->>'orders_sum')::numeric) proceeds
                        FROM agg_nm_day WHERE account_id=%s AND nm_id=%s AND day BETWEEN %s AND %s""",
                     (shop, nm, start, end)).fetchone()
    card = c.execute("SELECT vendor_code, title, data->'photos'->0->>'tm' photo FROM nomenclature WHERE account_id=%s AND nm_id=%s",
                     (shop, nm)).fetchone() or {}
    meta = {r["comp_nm_id"]: r for r in comps}
    out = []
    for i in ids:
        w = rows.get(i) or {}
        report=reports.get(i)
        carried=set(report['carried_fields']) if report else set()
        vno,source=_vno(w,carried)
        cerebro = w.get("cerebro_proceeds")
        state="loading" if i in waiting else "error" if i in failed or err and not received else "ready" if i in received else "missing"
        out.append({"report_from":report['date_from'] if report else None,"report_to":report['date_to'] if report else None,
                    "fetched_at":report['fetched_at'] if report else None,
                    "partial_update":bool(report and set(report['carried_fields']).intersection(FIELDS.split(","))),
                    "other_period":bool(report and (str(report['date_from']),str(report['date_to']))!=(str(start),str(end))),
                    "cerebro_proceeds":cerebro, "cerebro_saved": "cerebro_proceeds" in carried,
                    "vno":vno, "vno_source":source, "avg_price":w.get("avg_price"), "report_state":state,
                    "nm_id": i, "mine": i == nm, "name": w.get("name") or (card.get("title") if i == nm else None),
                    "image": w.get("image") or (card.get("photo") if i == nm else None), "url": _wb_url(i),
                    "note": meta.get(i, {}).get("note"), "who": meta.get(i, {}).get("who"), "in_wildbox": bool(w),
                    **{k: w.get(k) for k in ("proceeds", "orders", "price", "old_price", "discount", "quantity", "rating", "reviews",
                                             "reviews_diff", "lost_proceeds", "in_stock_percent", "wh_avg_position", "count_keywords",
                                             "sales_percent", "seller", "brand", "create_date")},
                    "promos": w.get("promos")})
    return {"nm_id": nm, "vendor_code": card.get("vendor_code"), "period": period, "rows": out, "error": err, "notes": notes, "pending": pending, "period_notice": notice, "date_from": start if period else None, "date_to": end if period else None,
            "ours": {k: (float(v) if v is not None else None) for k, v in (mine or {}).items()}}


def fill_comparison(c, shop, result):
    """Supplement missing API values in this view only, never combine different periods."""
    if not result.get("period") or not result.get("rows"):
        return
    start, end = result["date_from"], result["date_to"]
    rows = {r["nm_id"]:r for r in result["rows"]}
    for saved in c.execute("""SELECT nm_id, vno, cerebro_proceeds, updated_at FROM competitor_wildbox_values
                            WHERE account_id=%s AND date_from=%s AND date_to=%s AND nm_id=ANY(%s)""",
                           (shop, start, end, list(rows))):
        row = rows[saved["nm_id"]]
        if row.get("other_period"):
                                                                                          
            identity = {k:row.get(k) for k in ("nm_id","name","mine","image","url","note","who","report_state")}
            row.clear()
            row.update(identity, other_period=False, in_wildbox=False)
        if saved["vno"] is not None and (row.get("vno") is None or row.get("vno_source")=="estimate"):
            row.update(vno=float(saved["vno"]), vno_source="import")
        if saved["cerebro_proceeds"] is not None and row.get("cerebro_proceeds") is None:
            row.update(cerebro_proceeds=float(saved["cerebro_proceeds"]), cerebro_import=True)
        if row.get("vno_source")=="import" or row.get("cerebro_import"):
            row["imported_at"] = saved["updated_at"]
            if not row.get("in_wildbox"):
                row.update(report_from=start, report_to=end)


def _suggest_row(row, have):
    vno, source = _vno(row, ())
    return {**row, "vno": vno, "vno_source": source, "added": int(row["id"]) in have}


def suggest(c, shop: int, nm: int) -> dict:
    """WB shelf membership and Wildbox period metrics can be available independently."""
    tok = report_token(c, shop)
    have = {r["comp_nm_id"] for r in c.execute("SELECT comp_nm_id FROM competitors WHERE account_id=%s AND nm_id=%s", (shop, nm))}
    snap = c.execute("SELECT day,nms FROM shelf_snap WHERE nm_id=%s AND kind=1 ORDER BY day DESC LIMIT 1",(nm,)).fetchone()
    fields = "proceeds,cerebro_proceeds,vno,avg_price,orders,price,rating,reviews,reviews_diff,quantity"
    ids = list(dict.fromkeys(x for x in (snap["nms"] or []) if x != nm))[:20] if snap else []
    if not ids:
        try:
            if not tok:
                raise WildboxError(NO_KEY)
            result = products(c,tok,{"similar":nm,"period":30},fields,ttl_h=24)
            return {"rows":[_suggest_row(r, have) for r in result["rows"] if int(r["id"]) != nm],"error":None}
        except WildboxError as e:
            return {"rows":[],"error":str(e)}
    meta = {r["nm_id"]:r for r in c.execute("SELECT nm_id,name FROM shelf_cards WHERE nm_id=ANY(%s)",(ids,))}
    metrics,error = {},None
    if ids and tok:
        try:
            data=products(c,tok,{"product_ids":",".join(map(str,ids)),"period":30},fields,ttl_h=24)
            metrics={int(r["id"]):r for r in data["rows"]}
            missing=sum(all(metrics.get(i,{}).get(k) is None for k in ("proceeds","cerebro_proceeds")) for i in ids)
            if missing:
                error=f"У {missing} из {len(ids)} похожих товаров нет выручки Wildbox за период."
        except WildboxError as e:
            error=str(e)
    elif ids:
        error=NO_KEY
    rows=[_suggest_row({"id":i,"name":meta.get(i,{}).get("name"),**metrics.get(i,{})}, have) for i in ids]
    return {"rows":rows,"day":str(snap["day"]),"error":error}


                             
def _events(prev: dict, cur: dict, hist: list[dict]) -> list[tuple[str, dict | None, dict | None]]:
    ev = []
    p0, p1 = prev.get("price"), cur.get("price")
    if p0 and p1 and abs(p1 - p0) / p0 >= 0.03:
        ev.append(("price_up" if p1 > p0 else "price_down", {"price": round(p0)}, {"price": round(p1)}))
    q0, q1 = prev.get("quantity"), cur.get("quantity")
    if q0 is not None and q1 is not None:
        if q0 > 0 and q1 == 0:
            ev.append(("out_of_stock", {"quantity": q0}, {"quantity": 0}))
        elif q0 == 0 and q1 > 0:
            ev.append(("back_in_stock", {"quantity": 0}, {"quantity": q1}))
    r0, r1 = prev.get("rating"), cur.get("rating")
    if r0 and r1 and abs(r1 - r0) >= 0.1:
        ev.append(("rating_up" if r1 > r0 else "rating_down", {"rating": r0}, {"rating": r1}))
    v0, v1 = prev.get("reviews"), cur.get("reviews")
    if v0 is not None and v1 is not None and v1 - v0 >= max(20, v0 * 0.05):
        ev.append(("reviews_jump", {"reviews": v0}, {"reviews": v1}))
    base = [h["orders"] for h in hist if h.get("orders") is not None]
    o1 = cur.get("orders")
    if len(base) >= 3 and o1 is not None:
        avg = sum(base) / len(base)
        if o1 >= max(10, avg * 2):
            ev.append(("orders_spike", {"orders_avg": round(avg, 1)}, {"orders": o1}))
        elif avg >= 5 and o1 <= avg * 0.4:
            ev.append(("orders_drop", {"orders_avg": round(avg, 1)}, {"orders": o1}))
    if prev.get("promos") is not None and cur.get("promos") is not None and prev.get("promos") != cur.get("promos"):
        ev.append(("promo", {"promos": prev.get("promos")}, {"promos": cur.get("promos")}))
    return ev


def _actual_day(notes, asked: date) -> date:
    """Wildbox досчитывает последние дни с задержкой (1–3 дня) и сам подменяет дату — берём ту, что он назвал в notes."""
    import re
    for n in [notes] if isinstance(notes, str) else notes or []:
        m = re.search(r"по (\d{4}-\d{2}-\d{2})", str(n))
        if m:
            return min(asked, date.fromisoformat(m.group(1)))
    return asked


def monitor_day(day: date | None = None) -> dict:
    """Снимок конкурентов за последний готовый у Wildbox день — по каждому кабинету его ключом (наборами по 20)
    и события по сравнению с прошлым снимком. Повторный запуск в тот же день ничего не тратит (кэш и уже снятые)."""
    asked = day or today_msk() - timedelta(days=1)
    out = {"asked": str(asked), "workspaces": 0, "competitors": 0, "new_snaps": 0, "events": 0, "errors": []}
    with db.connect() as c:
        wss = [r["workspace_id"] for r in c.execute("SELECT DISTINCT workspace_id FROM workspace_secrets WHERE kind IN ('wildbox','wildbox_mcp','wildbox_assistant_mcp')")]
        for ws in wss:
            account = c.execute("SELECT id FROM accounts WHERE workspace_id=%s AND marketplace='wb' ORDER BY id LIMIT 1",(ws,)).fetchone()
            tok = report_token(c, account["id"]) if account else None
            ids = [r["comp_nm_id"] for r in c.execute("""SELECT DISTINCT k.comp_nm_id FROM competitors k JOIN accounts a ON a.id=k.account_id
                                                          WHERE a.workspace_id=%s ORDER BY 1""", (ws,))]
            if not tok or not ids:
                continue
            out["workspaces"] += 1
            out["competitors"] += len(ids)
            for i in range(0, len(ids), 20):
                part = ids[i:i + 20]
                try:
                    res = products(c, tok, {"product_ids": ",".join(map(str, part)), "date_from": asked.isoformat(), "date_to": asked.isoformat()},
                                   SNAP_FIELDS, ttl_h=20)
                except WildboxError as e:
                    out["errors"].append(f"кабинет {ws}: {str(e)[:120]}")
                    break
                actual = _actual_day(res.get("notes"), asked)
                out["day"] = str(actual)
                for r in res["rows"]:
                    nm = int(r["id"])
                    if c.execute("SELECT 1 FROM market_snap WHERE nm_id=%s AND day=%s", (nm, actual)).fetchone():
                        continue
                    c.execute("INSERT INTO market_snap(nm_id,day,data) VALUES (%s,%s,%s)", (nm, actual, json.dumps(r, ensure_ascii=False, default=str)))
                    out["new_snaps"] += 1
                    prev = c.execute("SELECT data FROM market_snap WHERE nm_id=%s AND day<%s ORDER BY day DESC LIMIT 1", (nm, actual)).fetchone()
                    hist = [h["data"] for h in c.execute("SELECT data FROM market_snap WHERE nm_id=%s AND day<%s AND day>=%s",
                                                           (nm, actual, actual - timedelta(days=7)))]
                    if prev:
                        for kind, old, new in _events(prev["data"], r, hist):
                            c.execute("""INSERT INTO competitor_events(comp_nm_id,day,kind,old_value,new_value) VALUES (%s,%s,%s,%s,%s)
                                         ON CONFLICT DO NOTHING""", (nm, actual, kind, json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)))
                            out["events"] += 1
                c.commit()
    return out


def events_for_shop(c, shop: int, day: date) -> list[dict]:
    from .tabs.manage import EVENT_TITLE
    rows = c.execute("""SELECT e.comp_nm_id, e.kind, e.old_value, e.new_value, s.data->>'name' name,
                               array_agg(DISTINCT n.vendor_code) mine
                        FROM competitor_events e JOIN competitors k ON k.comp_nm_id=e.comp_nm_id AND k.account_id=%s
                        LEFT JOIN nomenclature n ON n.account_id=k.account_id AND n.nm_id=k.nm_id
                        LEFT JOIN market_snap s ON s.nm_id=e.comp_nm_id AND s.day=e.day
                        WHERE e.day BETWEEN %s AND %s GROUP BY e.id, s.data""", (shop, day - timedelta(days=2), day)).fetchall()
    return [{**r, "title": EVENT_TITLE.get(r["kind"], r["kind"])} for r in rows]


if __name__ == "__main__":
    print(monitor_day())
