"""Воронка WB: недельная история по артикулам и полные дневные отчёты за год."""

from ..config import today_msk
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import math
import re
from zoneinfo import ZoneInfo

from .. import config

from . import raw


MAX_REQ_PER_RUN = 15                                                                                                                        


def run(ctx) -> dict:
    from ..exclusions import excluded
    ex = excluded(ctx.c, ctx.acc["id"])
    st = ctx.state("funnel")
                                                                                                                               
                                                                              
    weekly = not st.get("full_on") or (today_msk() - date.fromisoformat(st["full_on"])).days >= 7
    full = weekly and not st.get("offset") or st.get("full_pass")
    if full:
        q = "SELECT nm_id FROM nomenclature WHERE account_id=%(a)s ORDER BY nm_id"
    else:
        q = """SELECT nm_id FROM nomenclature n WHERE account_id=%(a)s AND (
                 EXISTS (SELECT 1 FROM orders o WHERE o.account_id=n.account_id AND o.nm_id=n.nm_id AND o.order_dt > now() - interval '60 days')
                 OR EXISTS (SELECT 1 FROM stocks_wb_snap w WHERE w.account_id=n.account_id AND w.nm_id=n.nm_id AND w.quantity > 0
                            AND w.snap_at = (SELECT max(snap_at) FROM stocks_wb_snap WHERE account_id=n.account_id))
                 OR EXISTS (SELECT 1 FROM stocks_seller_snap w WHERE w.account_id=n.account_id AND w.nm_id=n.nm_id AND w.quantity > 0
                            AND w.snap_at = (SELECT max(snap_at) FROM stocks_seller_snap WHERE account_id=n.account_id))
               ) ORDER BY nm_id"""
    nms = [r["nm_id"] for r in ctx.c.execute(q, {"a": ctx.acc["id"]}).fetchall() if r["nm_id"] not in ex]
    end = today_msk()
    beg = end - timedelta(days=6)
    n = 0
    start = int(st.get("offset") or 0)
    if start >= len(nms):
        start = 0
    stop = min(len(nms), start + 20 * MAX_REQ_PER_RUN)
    for i in range(start, stop, 20):
        body = {"selectedPeriod": {"start": beg.isoformat(), "end": end.isoformat()}, "nmIds": nms[i:i + 20],
                "skipDeletedNm": False, "aggregationLevel": "day"}
        data = ctx.wb.call("analytics", "/api/analytics/v3/sales-funnel/products/history", "POST", body=body) or []
        for prod in data:
            nm = prod["product"]["nmId"]
            for h in prod.get("history") or []:
                d = h["date"][:10]
                raw.put(ctx, "funnel", f"{nm}|{d}", d, {"nmId": nm, **h})
                n += 1
        ctx.c.commit()
    nxt = stop if stop < len(nms) else 0
    cur = {"offset": nxt, "full_on": st.get("full_on")}
    if full:
        cur["full_pass"] = bool(nxt)                                                              
        if not nxt:
            cur["full_on"] = str(today_msk())
    return {"nm": stop - start, "of": len(nms), "day_rows": n, "full": bool(full), "cursor": cur}


DAY_PATH = "/api/analytics/v3/sales-funnel/products"
PAGE_SIZE = 1000
MAX_DAY_REQUESTS = 15
MAX_ARCHIVED_DAYS = 96
MSK = ZoneInfo("Europe/Moscow")


def _body(day, offset):
    return {"selectedPeriod": {"start": str(day), "end": str(day)}, "nmIds": [],
            "skipDeletedNm": False, "limit": PAGE_SIZE, "offset": offset}


def _products(response, day):
    data = response.get("data") if isinstance(response, dict) else None
    products = data.get("products") if isinstance(data, dict) and not response.get("error") else None
    if not isinstance(products, list) or len(products) > PAGE_SIZE:
        raise ValueError("WB не вернул страницу дневной воронки")
    orders = {}
    for item in products:
        nm = item["product"]["nmId"]
        values = item["statistic"]["selected"]
        count, amount = values["orderCount"], values["orderSum"]
        if (type(nm) is not int or nm <= 0 or str(nm) in orders
                or values.get("period") != {"start": str(day), "end": str(day)}
                or type(count) is not int or count < 0
                or type(amount) not in (float, int) or not math.isfinite(amount) or amount < 0
                or (count == 0 and amount != 0)):
            raise ValueError("WB вернул несогласованные данные дневной воронки")
        orders[str(nm)] = [count, amount]
    return products, orders


def _archive_paths(ctx, days):
    if not days:
        return {}
    rows = ctx.c.execute("""SELECT DISTINCT ON (params->'body'->'selectedPeriod'->>'start')
                       params->'body'->'selectedPeriod'->>'start' AS day, archive
                  FROM api_log WHERE account_id=%s AND method=%s AND status=200 AND error IS NULL
                    AND archive IS NOT NULL AND params->'body'->>'offset'='0'
                    AND params->'body'->'selectedPeriod'->>'start'=ANY(%s)
                  ORDER BY params->'body'->'selectedPeriod'->>'start', started_at DESC, id DESC""",
                         (ctx.acc["id"], "POST analytics" + DAY_PATH, [str(d) for d in days]))
    return {str(r["day"]): r["archive"] for r in rows}


def _archived(ctx, path, day, today):
                                                                                  
    prefix = f"data/raw/{ctx.acc['name']}/analytics_api_analytics_v3_sales_funnel_products/"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", ctx.acc["name"]) or not path or not path.startswith(prefix):
        return None
    filename = path[len(prefix):]
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{6}_[0-9]{6}\.json\.gz", filename):
        return None
    try:
        with gzip.open(config.RAW_ARCHIVE / ctx.acc["name"] / "analytics_api_analytics_v3_sales_funnel_products" / filename) as f:
            record = json.load(f)
        request = record["request"]
        stamp = datetime.fromisoformat(record["fetched_at"])
        if (request["method"] != "POST" or request["path"] != DAY_PATH or request["body"] != _body(day, 0)
                or not stamp.tzinfo or (day != today and stamp.astimezone(MSK).date() <= day)):
            return None
        products, orders = _products(record["response"], day)
        if len(products) < PAGE_SIZE:
            return stamp, products, orders
    except (OSError, EOFError, ValueError, KeyError, TypeError):
        pass                                                                             
    return None


def _save_report(ctx, day, stamp, orders):
    raw.put(ctx, "funnel_day_orders", str(day), day, {"as_of": stamp.isoformat(), "orders": orders})


def _save_products(ctx, day, products):
                                                                                                 
    ids = [f"{p['product']['nmId']}|{day}" for p in products]
    seen = {r["row_key"]: r["data"] for r in ctx.c.execute(
        "SELECT row_key,data FROM raw_rows WHERE account_id=%s AND source='funnel_day' AND row_key=ANY(%s)",
        (ctx.acc["id"], ids))}
    for key, p in zip(ids, products):
        pr = p["product"]
        old = seen.get(key, {})
        rating = {k: old[k] if old.get(k) is not None else pr.get(k) for k in ("productRating", "feedbackRating")}
        record = {"nmId": pr["nmId"], **rating, "stocks": pr.get("stocks"), **p["statistic"]["selected"]}
        if record != old:
            raw.put(ctx, "funnel_day", key, day, record)


def run_days(ctx) -> dict:
    today = today_msk()
    now = datetime.now(timezone.utc)
    oldest = today - timedelta(days=ctx.depth(364))
    dates = [today - timedelta(days=i) for i in range((today - oldest).days + 1)]
    times = {r["row_date"]: datetime.fromisoformat(r["stamp"]) for r in ctx.c.execute(
        """SELECT row_date,data->>'as_of' AS stamp FROM raw_rows WHERE account_id=%s
           AND source='funnel_day_orders' AND row_date BETWEEN %s AND %s AND data ? 'as_of'""",
        (ctx.acc["id"], oldest, today))}
    missing = {d for d in dates if d not in times or (d < today and times[d].astimezone(MSK).date() <= d)}
    state = ctx.state("funnel_days")
                                                                                           
    partial = {d: page for d, page in state.get("pages", {}).items()
               if date.fromisoformat(d) >= today - timedelta(days=364)
               and (d == str(today) or page["started_on"] > d)}
    cursor = {"coverage_version": 1, "backfilled": False, "pages": partial}

                                                                                  
                                                                                       
    archive = _archive_paths(ctx, missing)
    restored = misses = archived_products = 0
    for day in sorted(missing, reverse=True):
        if str(day) in partial or str(day) not in archive:
            continue
        saved = _archived(ctx, archive[str(day)], day, today)
        if not saved:
            misses += 1
            if misses == 4:
                break
            continue
        stamp, products, orders = saved
        _save_products(ctx, day, products)
        _save_report(ctx, day, stamp, orders)
        ctx.c.commit()
        times[day] = stamp
        missing.remove(day)
        restored += 1
        archived_products += len(products)
        if restored == MAX_ARCHIVED_DAYS or archived_products >= 10000:
            break

    recent = [d for d in [*dates[1:2], dates[0], *dates[2:8]] if d in missing or
              now - times[d] >= timedelta(minutes=118 if (today - d).days <= 1 else 355)]
    unfinished = [d for d in dates if str(d) in partial]
                                                                                
    days = dict.fromkeys([d for d in dates[1:2] if d in missing] + unfinished + recent + sorted(missing, reverse=True))
    requests = completed = rows = 0
    for day in days:
        if requests >= MAX_DAY_REQUESTS:
            break
        key = str(day)
        orders = partial.get(key, {}).get("orders", {})
        if day not in times:
                                                                                                
            ctx.c.execute("""INSERT INTO raw_rows(account_id,source,row_key,row_date,data)
                             VALUES (%s,'funnel_day_orders',%s,%s,'{}')
                             ON CONFLICT DO NOTHING""", (ctx.acc["id"], key, day))
            ctx.c.commit()
        while requests < MAX_DAY_REQUESTS:
            requests += 1
            response = ctx.wb.call("analytics", DAY_PATH, "POST", body=_body(day, len(orders)), max_wait=60)
            products, page = _products(response, day)
            if orders.keys() & page.keys():
                partial.pop(key, None)
                ctx.save_state("funnel_days", cursor, ok=False)
                raise ValueError("Состав страниц воронки WB изменился во время загрузки")
            _save_products(ctx, day, products)
            rows += len(products)
            orders.update(page)
            if len(products) < PAGE_SIZE:
                _save_report(ctx, day, now, orders)
                partial.pop(key, None)
                missing.discard(day)
                completed += 1
            else:
                partial[key] = {"orders": orders, "started_on": str(today)}
            ctx.save_state("funnel_days", cursor, ok=False)
            if len(products) < PAGE_SIZE:
                break
    cursor["backfilled"] = not missing and not any(d in partial for d in map(str, dates))
    return {"day_rows": rows, "days": completed, "archived_days": restored,
            "days_missing": len(missing), "cursor": cursor}
