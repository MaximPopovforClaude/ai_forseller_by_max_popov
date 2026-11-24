# Исходный код репрайсера — Алексей Борисенко (Estetica-Arte/wb-repricer).
# Адаптация опубликована с разрешения правообладателя. См. docs/REPRICER.md.
"""Closed two-hour intervals and order-plan price ladder, upstream 36305a0."""
import datetime

SLOTS = [(i * 2, i * 2 + 2) for i in range(12)]
BANDS = (
    (0, 10, "down", 5), (10, 20, "down", 5), (20, 30, "down", 5),
    (30, 40, "down", 4), (40, 50, "down", 4), (50, 60, "down", 4),
    (60, 70, "down", 3), (70, 80, "down", 2), (80, 90, "down", 1),
    (90, 100, "same", 0), (100, 110, "same", 0),
    (110, 120, "up", 2), (120, 130, "up", 3), (130, 140, "up", 4),
)
def curve_min(data):
    """Сколько заказов за 30 полных суток нужно, чтобы брать карту артикула."""
    try:
        n = int(data.get("curve_min") or 100)
    except (TypeError, ValueError):
        n = 100
    return n if n >= 1 else 100


def orders_30(data, row):
    """Заказы артикула за последние 30 полных суток, не за удлинённое окно."""
    if isinstance(row, dict) and isinstance(row.get("n30"), (int, float)):
        return int(row["n30"])
    start = str((data or {}).get("curves_from") or "")
    frm = str((row or {}).get("from") or "")
    if frm and start and frm < start:
        return -1
    try:
        return int((row or {}).get("n") or 0)
    except (TypeError, ValueError):
        return 0


def shares_of(data, art):
    """Доля отрезков. Хватает заказов за 30 суток – карта артикула, иначе карта магазина."""
    row = (data.get("curves") or {}).get(art) or {}
    slots = row.get("slots") or []
    if orders_30(data, row) >= curve_min(data) and len(slots) == 12 and abs(sum(slots) - 1) < 0.05:
        return slots
    shop = data.get("shop_slots") or []
    if len(shop) == 12 and abs(sum(shop) - 1) < 0.05:
        return shop
    return [1 / 12] * 12


def measurement(moment):
    """День и индекс последнего закрытого отрезка.

    0 – это 00–02, 11 – это 22–24. Замер в 02:00 закрывает первый отрезок,
    в полночь – весь вчерашний день. До 02:00 нового дня закрытого отрезка нет.
    Незакрытый отрезок в сумму не входит.
    """
    if moment.hour == 0 and moment.minute < 30:
        return moment.date() - datetime.timedelta(days=1), 11
    end_hour = (moment.hour // 2) * 2
    if end_hour < 2:
        return None
    return moment.date(), end_hour // 2 - 1


def due_plan(plan, shares, last):
    """Доля карты и план заказов с полуночи по закрытый отрезок включительно."""
    share = sum(shares[: last + 1])
    return share, plan * share


def bands_of(data):
    raw = data.get("bands")
    if not isinstance(raw, list) or not raw:
        return [{"from": a, "to": b, "dir": d, "pct": p} for a, b, d, p in BANDS]
    return sorted(raw, key=lambda b: b.get("from") or 0)


def band_for(pct, bands):
    for item in bands:
        if item["from"] <= pct < item["to"]:
            return item
    if bands and pct >= bands[-1]["from"]:
        return bands[-1]
    return bands[0] if bands else {"dir": "same", "pct": 0, "from": 0, "to": 0}


def quote_price(base, fill_pct, bands, floor):
    """Цена со скидкой продавца, до СПП, от утренней базы и процента плана."""
    band = band_for(fill_pct, bands)
    sign = {"down": -1, "up": 1}.get(band.get("dir"), 0)
    raw = max(1, round(base * (1 + sign * float(band.get("pct") or 0) / 100)))
    floor = int(floor or 0)
    at_floor = False
    way = band.get("dir") or "same"
    step = band.get("pct") or 0
    if floor and sign < 0 and raw < floor:
        at_floor = True
        raw = base if floor >= base else floor
        if raw >= base:
            way, step = "same", 0
        else:
            way = "down"
            step = round((base - raw) / base * 100, 2)
    return raw, way, step, at_floor
