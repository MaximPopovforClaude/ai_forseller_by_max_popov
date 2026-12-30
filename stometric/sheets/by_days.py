"""Self-hosted application component."""

from collections import defaultdict
from datetime import date

from ..agg import nm_day
from .dash5 import order_note, rounded
from . import funnel_orders

ROWS = [                                                                       
    (3, "Кол-во заказов ВСЕГО, шт", "orders", 1, "int"), (4, "Сумма заказов с учетом скидки продавца, руб", "orders_sum", 1, "money"),
    (5, "Сумма заказов с учетом скидки ВБ (СПП), руб", "orders_sum_spp", 1, "money"),
    (6, "в т.ч. кол-во заказов со статусом Отменен", "cx_orders", 1, "int"),
    (7, "в т.ч. сумма заказов со статусом Отменен, руб", "cx_orders_sum", 1, "money"),
    (8, "в т.ч. доля заказов со статусом Отменен, %", lambda V: _d(V[6], V[11]), 0, "pct"),
    (9, "в т.ч. кол-во заказов со статусом НЕотменен", "ok_orders", 1, "int"),
    (10, "в т.ч. сумма заказов со статусом НЕотменен, руб", "ok_orders_sum", 1, "money"),
    (11, "Конверсии (заказали товаров)", "f_orders", 1, "int"), (12, "Конверсии (заказали на сумму), руб", "f_orders_sum", 1, "money"),
    (funnel_orders.SPP_ROW, "Заказы из воронки WB: сумма с учетом СПП (оценка), руб", "f_orders_sum_spp", 1, "money"),
    (13, "Кол-во выкупов, шт", "buyouts", 1, "int"), (14, "Кол-во Отмененных/Невыкупленных заказов, шт", "cxd_orders", 1, "int"),
    (15, "Сумма Отмененных/Невыкупленных заказов, руб", "cxd_sum_spp", 1, "money"),
    (16, "Доля Отмененных/Невыкупленных заказов от общего кол-ва заказов, %", lambda V: _d(V[14], V[11]), 0, "pct"),
    (17, "Сумма выкупов ДО скидки ВБ (СПП), руб", "buyouts_sum_before_spp", 1, "money"),
    (18, "Сумма выкупов (оплачено покупателем), руб", "buyouts_sum", 1, "money"),
    (19, "Сумма комиссии за минусом скидки ВБ (СПП), руб", "commission", -1, "money"),
    (20, "Фактическая комиссия WB, %", lambda V: _d(V[19], V[17]) * -1, 0, "pct"),
    (21, "К оплате продавцу, руб", "for_pay", 1, "money"), (22, "Сумма логистики, руб", "logistics", -1, "money"),
    (23, "Себестоимость, руб", "cost", 1, "money"), (24, "Маржа, руб", lambda V: V[21] + V[22] - V[23], 0, "money"),
    (25, "Маржа, %", lambda V: _d(V[24], V[17]), 0, "pct"), (26, "Расходы на рекламу, руб", "ads", -1, "money"),
    (27, "ДРР от суммы заказов с учетом скидки продавца, %", lambda V: _d(-V[26], V[12]), 0, "pct"),
    (28, "ДРР от суммы выкупов ДО скидки ВБ (СПП), %", lambda V: _d(V[26], V[17]) * -1, 0, "pct"),
    (29, "Платное хранение, руб", "storage", -1, "money"), (30, "Платная приемка, руб", "acceptance_sum", -1, "money"),
    (31, "НАЛОГ, руб", "tax", 0, "money"),
    (32, "Прибыль за минусом налога, руб", lambda V: V[24] + V[26] + V[29] + V[31], 0, "money"),
    (33, "Прибыль за минусом налога от суммы выкупов ДО скидки ВБ (СПП), %", lambda V: _d(V[32], V[17]), 0, "pct"),
    (34, "Кол-во возвратов, шт", "returns", 1, "int"), (35, "Сумма возвратов (к оплате продавцу), руб", "returns_for_pay", 1, "money"),
]

                                                                                
_LABELS = {
    11: "Заказы из воронки WB: количество, шт",
    12: "Заказы из воронки WB: сумма до СПП, руб",
    3: "Заказы из статистики WB: количество, шт",
    4: "Заказы из статистики WB: сумма со скидкой продавца, руб",
    5: "Заказы из статистики WB: сумма с учетом СПП, руб",
    6: "Отменённые заказы из статистики WB: количество, шт",
    7: "Отменённые заказы из статистики WB: сумма до СПП, руб",
    8: "Отменённые заказы из статистики к заказам воронки, %",
    9: "Неотменённые заказы из статистики WB: количество, шт",
    10: "Неотменённые заказы из статистики WB: сумма до СПП, руб",
    16: "Отмены/невыкупы из статистики к заказам воронки, %",
}
DASHBOARD_ROWS = [r for r in ROWS if r[0] in (11, 12, funnel_orders.SPP_ROW)] + [r for r in ROWS if r[0] not in (11, 12, funnel_orders.SPP_ROW)]


def _d(a, b):
    if a is None or b is None:
        return None
    return a / b if b else 0


def compute(c, shop: int, df: date, dt: date, nm_ids=None, *, order_source="funnel", monthly=False) -> dict:
    if order_source not in ("funnel", "statistics"):
        raise ValueError("Unknown dashboard order source")
    report_rows = DASHBOARD_ROWS
    labels = _LABELS
    if order_source == "statistics":
        overrides = {8: lambda V: _d(V[6], V[3]), 16: lambda V: _d(V[14], V[3]),
                     27: lambda V: _d(-V[26], V[4])}
        report_rows = [(n, lab, overrides.get(n, k), sign, fmt) for n, lab, k, sign, fmt in ROWS]
        labels = {n: lab for n, lab in _LABELS.items() if n not in (8, 16)}
    rows = nm_day.iter_cached(c, shop, df, dt, nm_ids)
    from .. import vat
    history = vat.timeline(c, shop, dt)
    tax = history[-1] if history else vat.EMPTY
    S = defaultdict(lambda: defaultdict(float))
    missing = defaultdict(set)
    funnel_keys = {"f_orders", "f_orders_sum", "f_orders_sum_spp"}
    source = funnel_orders.report_rows(c, shop, df, dt, nm_ids, rows)
    fields = [k for _, _, k, _, _ in ROWS if isinstance(k, str) and k != "tax"]
    seen = set()
    for r in funnel_orders.finance_rows(c, shop, source, {}, vat_enabled=False, financial=False):
        day = r["day"]
        month = day.isoformat()[:7]
        if r.get("nm_id") is not None or r.get("f_orders") is not None:
            seen.add(month)
        for k in fields:
            value = r.get(k)
            if value is not None:
                amount = float(value)
                S[day][k] += amount
                S[month][k] += amount
            elif k in funnel_keys:
                missing[day].add(k)
                missing[month].add(k)
    days = []
    d = dt
    while d >= df:
        days.append(d)
        d = date.fromordinal(d.toordinal() - 1)
    statistics = ('orders','orders_sum','orders_sum_spp','ok_orders','ok_orders_sum','cx_orders','cx_orders_sum')
    covered = {r['row_date'] for r in c.execute("""SELECT row_date FROM raw_rows
        WHERE account_id=%s AND source='statistics_orders_complete' AND row_date BETWEEN %s AND %s""",(shop,df,dt))}
                                                                         
                                                 
    if covered or nm_ids:
        from ..exclusions import excluded
        ignored=list(excluded(c,shop))
                                                                                  
        fresh={r['day']:r for r in c.execute("""SELECT order_dt::date AS day,count(*) AS orders,
            sum(price_with_disc) AS orders_sum,sum(finished_price) AS orders_sum_spp,
            count(*) FILTER(WHERE NOT is_cancel) AS ok_orders,coalesce(sum(price_with_disc) FILTER(WHERE NOT is_cancel),0) AS ok_orders_sum,
            count(*) FILTER(WHERE is_cancel) AS cx_orders,coalesce(sum(price_with_disc) FILTER(WHERE is_cancel),0) AS cx_orders_sum
            FROM orders WHERE account_id=%s AND order_dt>=%s AND order_dt<%s::date+1
              AND (%s::bigint[] IS NULL OR nm_id=ANY(%s::bigint[])) AND NOT(nm_id=ANY(%s::bigint[]))
            GROUP BY order_dt::date""",(shop,df,dt,nm_ids or None,nm_ids or None,ignored))}
        for day in covered | fresh.keys():
            values=fresh.get(day)
            for k in statistics:
                if values and values[k] is None:
                    S[day].pop(k,None)
                else:
                    S[day][k]=float(values[k]) if values else 0
    for day in days:
        month=day.strftime('%Y-%m')
        for k in funnel_keys:
            if k not in S[day]:
                missing[month].add(k)
        for k in statistics:
            if k not in S[day] or (day not in covered and not S[day].get('orders')):
                missing[day].add(k)
                missing[month].add(k)
    for month in {d.strftime('%Y-%m') for d in days}:
        for k in statistics:
            S[month][k]=sum(S[d].get(k,0) for d in days if d.strftime('%Y-%m')==month)
    cols = []
    for d in days:                                                                                 
        nxt = date.fromordinal(d.toordinal() + 1)
        if d == dt or nxt.month != d.month:
            cols.append(d.strftime("%Y-%m"))
        if not monthly:
            cols.append(d)
    def tax_for(col):
        if isinstance(col, date):
            start = end = col
        else:
            month_days = [day for day in days if day.isoformat()[:7] == col]
            start, end = month_days[-1], month_days[0]
        parts = vat.intervals(history, start, end)
        result = 0.0
        for first, last, setting in parts:
            if len(parts) == 1:
                amounts = S[col]
            else:
                amounts = defaultdict(float)
                for day in days:
                    if first <= day <= last:
                        for k, v in S[day].items():
                            amounts[k] += v
            if setting["regime"] not in vat.USN:
                continue
            paid = amounts["buyouts_sum"]
            profit = amounts["for_pay"] - amounts["logistics"] - amounts["cost"] - amounts["ads"] - amounts["storage"]
            if setting.get("vat_mode"):
                fees = sum(amounts[k] for k in ("commission", "logistics", "ads", "storage", "acceptance_sum"))
                result += vat.sale_tax(setting, paid, profit, amounts["cost"], fees)
            else:
                result -= float(setting["rate"]) * (paid if setting["regime"] == "УСН доход" else max(0, profit))
        return result

    vals = {}
    seen.update(d.isoformat()[:7] for d in covered)
    for col in cols:
        if monthly and col not in seen:
            vals[col] = dict.fromkeys(n for n, *_ in report_rows)
            continue
        V = {}
        for n, _, k, sign, _ in report_rows:
            if k == "tax":
                V[n] = tax_for(col)
            elif callable(k):
                V[n] = k(V)
            else:
                value = None if k in missing[col] else S[col].get(k, None if k in funnel_keys else 0.0)
                V[n] = value * sign if value is not None else None
        vals[col] = V
    months = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
    unit = "МЕСЯЦАМ" if monthly else "ДНЯМ"
    columns = [{"field": "label", "title": f"ПОКАЗАТЕЛИ ПО {unit} (СНО: {tax['regime']})", "type": "label"}]
    for col in cols:
        if isinstance(col, str):
            columns.append({"field": col, "title": f"{months[int(col[5:]) - 1]}. {col[:4]}", "type": "rowfmt"})
        else:
            columns.append({"field": col.isoformat(), "title": col.strftime("%d.%m"), "type": "rowfmt"})
    out = []
    for n, lab, k, sign, fmt in report_rows:
        row = {"row": n, "label": labels.get(n, lab), "fmt": fmt}
        for col in cols:
            row[col if isinstance(col, str) else col.isoformat()] = rounded(vals[col][n], 4 if fmt == "pct" else 2)
        out.append(row)
    return {"columns": columns, "rows": out, "layout": "sheet", "note": order_note(order_source) + " Пустая ячейка заказов означает, что исходных данных недостаточно. Дни без записей статистики получают ноль после полной загрузки. В этом листе маржа и прибыль — по фактическим продажам; выбор источника заказов меняет ДРР и доли отмен, а не результат продаж."}
