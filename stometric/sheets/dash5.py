"""Self-hosted application component."""

import calendar
import math
from collections import Counter
from ..config import today_msk
from datetime import date, timedelta
from decimal import Decimal

from ..agg import nm_day
from . import funnel_orders

                                                                                                                 
ROWS = [
    (6, "ЗАКАЗЫ И ПОТЕНЦИАЛЬНАЯ ПРИБЫЛЬ ПО ЗАКАЗАМ", "h", None),
    (7, "Сумма заказов с учетом скидки продавца, руб", "money", lambda S, R: S("orders_sum")),
    (8, "Заказы: количество заказов, шт", "int", lambda S, R: S("orders")),
    (9, "Сумма заказов с учетом скидки ВБ (СПП), руб", "money", lambda S, R: S("orders_sum_spp")),
    (10, "Средняя цена заказа с учетом скидки продавца, руб", "money", lambda S, R: _d(R(7), R(8))),
    (11, "Средняя СПП, %", "pct", lambda S, R: _d(R(7) - R(9), R(7))),
    (12, "Заказы в ЛК: Конверсии (заказали на сумму), руб", "money", lambda S, R: S("f_orders_sum")),
    (13, "Конверсии (заказали товаров)", "int", lambda S, R: S("f_orders")),
    (14, "Общий процент выкупа по всем товарам", "pct", "buyout_pct"),
    (15, "Сумма заказов с учетом процента выкупа, руб", "money", lambda S, R: R(7) * R(14)),
    (16, "Количество заказов с учетом процента выкупа, шт", "int", lambda S, R: round(R(8) * R(14))),
    (17, "Сумма заказов с учетом скидки ВБ (СПП) и процента выкупа, руб", "money", lambda S, R: R(9) * R(14)),
    (18, "Маржа по заказам с учётом процента выкупа, руб", "money", lambda S, R: R(15) + R(20) + R(21) - R(22)),
    (19, "Маржа по заказам с учётом процента выкупа, %", "pct", lambda S, R: _d(R(18), R(15))),
    (20, "Сумма комиссии по оферте с учётом процента выкупа, руб", "money", lambda S, R: -S("commission_offer_orders") * R(14)),
    (21, "Сумма расходов на логистику по заказам, руб", "money", lambda S, R: -S("logistics_orders")),
    (22, "Сумма себестоимости с учётом процента выкупа, руб", "money", lambda S, R: S("cost_orders") * R(14)),
    (23, "Расходы на рекламу (из УПД), руб", "money", lambda S, R: -S("ads_upd")),
    (24, "ДРР от суммы заказов с учетом скидки продавца, %", "pct", lambda S, R: _d(-R(23), R(7))),
    (25, "ДРР от суммы заказов с учетом процента выкупа, %", "pct", lambda S, R: _d(-R(23), R(15))),
    (26, "ДРР от прибыли, %", "pct", lambda S, R: _d(-R(23), R(35))),
                                                                                                              
    (231, "Реклама бонусами (Кэшбэк), руб", "money", lambda S, R: -S("ads_bonus")),
    (232, "Реклама всего: деньги + бонусы, руб", "money", lambda S, R: R(23) + R(231)),
    (233, "ДРР от суммы заказов: бонусы, %", "pct", lambda S, R: _d(-R(231), R(7))),
    (234, "ДРР от суммы заказов: всего (деньги + бонусы), %", "pct", lambda S, R: _d(-R(232), R(7))),
    (27, "Другие расходы WB", "money", lambda S, R: R(28) + R(29)),
    (28, "Платное хранение, руб", "money", lambda S, R: -S("storage")),
    (29, "Платная приемка, руб", "money", lambda S, R: -S("acceptance_sum")),
    (30, "ВСЕГО НАЛОГ по всем заказам с учётом процента выкупа, руб", "money", lambda S, R: R(32) + R(33) + R(34)),
    (31, "ВСЕГО НАЛОГ по всем заказам с учётом процента выкупа, %", "pct", lambda S, R: _d(-R(30), R(17))),
    (32, "Налог по заказам (СНО, оценка за период), руб", "money", "tax_orders"),
    (33, "Сумма НДС к начислению с заказов, руб", "money", lambda S, R: -S("vat_orders") * R(14)),
    (34, "Сумма НДС к вычету, руб", "money", "vat_deduct_orders"),
    (35, "Прибыль по заказам с учетом % выкупа за минусом налога, руб", "money", lambda S, R: R(18) + R(23) + R(27) + R(30)),
    (36, "Прибыль по заказам с учетом % выкупа за минусом налога, %", "pct", lambda S, R: _d(R(35), R(15))),
    (37, "ВЫКУПЫ И ОПЕРАТИВНАЯ ПРИБЫЛЬ БЕЗ УЧЕТА ВОЗВРАТОВ", "h", None),
    (38, "Сумма выкупов ДО скидки ВБ (СПП), руб", "money", lambda S, R: S("buyouts_sum_before_spp")),
    (39, "Выкупы: количество выкупов, шт", "int", lambda S, R: S("buyouts")),
    (40, "Сумма выкупов (оплачено покупателем), руб", "money", lambda S, R: S("buyouts_sum")),
    (41, "Средняя цена выкупа ДО скидки ВБ (СПП), руб", "money", lambda S, R: _d(R(38), R(39))),
    (42, "Средняя СПП, %", "pct", lambda S, R: _d(R(38) - R(40), R(38))),
    (43, "К оплате продавцу (выкупы), руб", "money", lambda S, R: R(40) + R(44)),
    (44, "Сумма комиссии за минусом скидки ВБ (СПП), руб", "money", lambda S, R: -S("commission")),
    (45, "Фактическая комиссия WB, %", "pct", lambda S, R: _d(R(44), -R(38))),
    (46, "Расчётная комиссия WB, %", "pct", lambda S, R: _d(R(38) - R(43), R(38))),
    (47, "Маржа по выкупам, руб", "money", lambda S, R: R(43) + R(49) - R(50) + R(51)),
    (48, "Маржа от суммы выкупов ДО скидки ВБ (СПП), %", "pct", lambda S, R: _d(R(47), R(38))),
    (49, "Сумма логистики по выкупам, руб", "money", lambda S, R: -S("logistics")),
    (50, "Сумма себестоимости выкупов, руб", "money", lambda S, R: S("cost")),
    (51, "Сумма эквайринга", "money", lambda S, R: -S("acquiring")),
    (52, "Расходы на рекламу, руб", "money", lambda S, R: -S("ads_upd")),
    (53, "ДРР от суммы выкупов ДО скидки ВБ (СПП), %", "pct", lambda S, R: _d(-R(52), R(38))),
    (54, "ДРР от оперативной прибыли, %", "pct", lambda S, R: _d(-R(52), R(63))),
    (541, "Реклама бонусами (Кэшбэк), руб", "money", lambda S, R: -S("ads_bonus")),
    (542, "Реклама всего: деньги + бонусы, руб", "money", lambda S, R: R(52) + R(541)),
    (543, "ДРР от суммы выкупов: бонусы, %", "pct", lambda S, R: _d(-R(541), R(38))),
    (544, "ДРР от суммы выкупов: всего (деньги + бонусы), %", "pct", lambda S, R: _d(-R(542), R(38))),
    (55, "Другие расходы WB", "money", lambda S, R: R(56) + R(57)),
    (56, "Платное хранение, руб", "money", lambda S, R: -S("storage")),
    (57, "Платная приемка, руб", "money", lambda S, R: -S("acceptance_sum")),
    (58, "ВСЕГО НАЛОГ по выкупам, руб", "money", lambda S, R: R(60) + R(61) + R(62)),
    (59, "ВСЕГО НАЛОГ от суммы выкупов (оплачено покупателем), %", "pct", lambda S, R: _d(-R(58), R(40))),
    (60, "Налог по выкупам (СНО, оценка за период), руб", "money", "tax_buyouts"),
    (61, "Сумма НДС к начислению с выкупов, руб", "money", lambda S, R: -S("vat_buyouts")),
    (62, "Сумма НДС к вычету, руб", "money", "vat_deduct_buyouts"),
    (63, "Оперативная прибыль за минусом налога, руб.", "money", lambda S, R: R(47) + R(58) + R(55) + R(52)),
    (64, "Прибыль за минусом налога от выкупов ДО скидки ВБ (СПП), %", "pct", lambda S, R: _d(R(63), R(38))),
    (65, "ОТМЕНЫ И ВОЗВРАТЫ", "h", None),
    (66, "Количество отмененных/невыкупленных заказов, шт", "int", lambda S, R: S("cxd_orders")),
    (67, "Сумма Отмененных/Невыкупленных заказов, руб", "money", lambda S, R: S("cxd_sum_spp")),
    (68, "Доля отмененных/невыкупленных заказов, %", "pct", lambda S, R: _d(R(66), R(8))),
    (69, "Количество возвратов, шт", "int", lambda S, R: S("returns")),
    (70, "Сумма возвратов (к оплате продавцу), руб", "money", lambda S, R: S("returns_for_pay")),
    (71, "Сумма себестоимости возвратов, руб", "money", lambda S, R: S("returns_cost")),
    (72, "Сумма уменьшения начисления НДС с возвратов, руб", "money", lambda S, R: S("vat_returns")),
    (73, "Сумма умен. вычета НДС с себес. возвратов, руб", "money", lambda S, R: -S("vat_deduct_returns")),
    (74, "ОПЕРАТИВНАЯ ПРИБЫЛЬ ЗА МИНУСОМ ВОЗВРАТОВ", "h", None),
    (75, "К оплате продавцу за минусом возвратов, руб", "money", lambda S, R: R(43) + R(70)),
    (76, "Маржа по выкупам за минусом возвратов, руб", "money", lambda S, R: R(47) + R(70) - R(71)),
    (77, "Маржа от суммы выкупов за минусом возвратов ДО скидки ВБ (СПП), %", "pct", lambda S, R: _d(R(76), R(38))),
    (78, "ВСЕГО НАЛОГ с учетом возвратов, руб", "money", lambda S, R: R(80) + R(81) + R(82)),
    (79, "ВСЕГО НАЛОГ с учётом возвратов от выкупов (оплачено покупателем), %", "pct", lambda S, R: _d(-R(78), R(40))),
    (80, "Налог по выкупам с учетом возвратов (СНО, оценка за период), руб", "money", "tax_returns"),
    (81, "Сумма НДС к начислению с выкупов с учетом возвратов, руб", "money", lambda S, R: -S("vat_buyouts") + R(72)),
    (82, "Сумма НДС к вычету с учетом возвратов, руб", "money", "vat_deduct_returns"),
    (83, "Оперативная прибыль с учётом возвратов за минусом налога, руб.", "money", lambda S, R: R(76) + R(78) + R(55) + R(52)),
    (84, "Прибыль с учётом возвратов за минусом налога от выкупов ДО скидки ВБ (СПП), %", "pct", lambda S, R: _d(R(83), R(38))),
    (88, "РЕНТАБЕЛЬНОСТЬ", "h", None),
    (89, "ROI: рентабельность по прибыли (заказы), %", "pct", lambda S, R: _d(R(35), R(22))),
    (90, "Рентабельность по прибыли (продажи), %", "pct", lambda S, R: _d(R(63), R(50))),
    (91, "Рентабельность по прибыли (продажи с учетом возвратов), %", "pct", lambda S, R: _d(R(83), R(50) - R(71))),
]
ROW = {n: (lab, fmt, f) for n, lab, fmt, f in ROWS}
RATIO = {n for n, _, fmt, _ in ROWS if fmt == "pct"}

                                                                              
ORDER_NOTE = ("Заказы и показатели по заказам рассчитываются из воронки WB. "
              "Сумма после СПП — оценка. Берём скидку из статистики того же артикула и дня. "
              "Если цены нет, используем последний подходящий замер витрины за этот день по Москве. "
              "Комиссия масштабируется по сумме, себестоимость и логистика — по количеству товаров. "
              "Расчёт идёт по артикулам и дням. При пропусках в исходных данных полный итог остаётся пустым. "
              "Отмены взяты из статистики; их отношение к заказам воронки не является когортным процентом отказов. "
              "Выкупы, возвраты и фактическая прибыль сохраняют свои источники.")
_ORDER_LABELS = {
    12: "Заказы из воронки WB: сумма до СПП, руб",
    13: "Заказы из воронки WB: количество, шт",
    7: "Заказы из статистики WB: сумма со скидкой продавца, руб",
    8: "Заказы из статистики WB: количество, шт",
    9: "Заказы из статистики WB: сумма с учетом СПП, руб",
    10: "Средняя цена заказа из воронки до СПП, руб",
    11: "Средняя СПП по заказам воронки (оценка), %",
    68: "Отмены/невыкупы из статистики к заказам воронки, %",
}
                                                                               
DASHBOARD_ROW = {**ROW,
    funnel_orders.SPP_ROW: ("Заказы из воронки WB: сумма с учетом СПП (оценка), руб", "money", lambda S,R: S("f_orders_sum_spp")),
    10: (_ORDER_LABELS[10], "money", lambda S,R: _d(R(12), R(13))),
    11: (_ORDER_LABELS[11], "pct", lambda S,R: _d(R(12)-R(funnel_orders.SPP_ROW), R(12))),
    15: (ROW[15][0], "money", lambda S,R: R(12)*R(14)),
    16: (ROW[16][0], "int", lambda S,R: round(R(13)*R(14))),
    17: (ROW[17][0], "money", lambda S,R: R(funnel_orders.SPP_ROW)*R(14)),
    20: (ROW[20][0], "money", lambda S,R: -S("f_commission_offer_orders")*R(14)),
    21: (ROW[21][0], "money", lambda S,R: -S("f_logistics_orders")),
    22: (ROW[22][0], "money", lambda S,R: S("f_cost_orders")*R(14)),
    24: (ROW[24][0], "pct", lambda S,R: _d(-R(23),R(12))),
    233: (ROW[233][0], "pct", lambda S,R: _d(-R(231),R(12))),
    234: (ROW[234][0], "pct", lambda S,R: _d(-R(232),R(12))),
    33: (ROW[33][0], "money", lambda S,R: -S("f_vat_orders")*R(14)),
    68: (_ORDER_LABELS[68], "pct", lambda S,R: _d(R(66),R(13))),
}
_DISPLAY_ORDER = [6, 12, 13, funnel_orders.SPP_ROW, *[n for n, _, _, _ in ROWS if n not in (6,12,13)]]
DASHBOARD_ROWS = [(n, _ORDER_LABELS.get(n, DASHBOARD_ROW[n][0]), DASHBOARD_ROW[n][1], DASHBOARD_ROW[n][2]) for n in _DISPLAY_ORDER]


STATISTICS_NOTE = ("Основа показателей по заказам — статистика WB. Маржа, прибыль, ДРР и рентабельность "
                   "по заказам используют количество, суммы и расходы статистики. Воронка показана отдельно для сверки; "
                   "её сумма после СПП остаётся оценкой по скидке того же артикула и дня. "
                   "Выкупы, возвраты и фактическая прибыль сохраняют свои источники.")


def dashboard_rows(order_source="funnel"):
    if order_source == "funnel":
        return DASHBOARD_ROWS
    labels = {n: label for n, label in _ORDER_LABELS.items() if n not in (10, 11, 68)}
    row_map = {**ROW, funnel_orders.SPP_ROW: DASHBOARD_ROW[funnel_orders.SPP_ROW]}
    order = [6, 7, 8, 9, 12, 13, funnel_orders.SPP_ROW,
             *[n for n, _, _, _ in ROWS if n not in (6, 7, 8, 9, 12, 13)]]
    return [(n, labels.get(n, row_map[n][0]), row_map[n][1], row_map[n][2]) for n in order]


def order_note(order_source="funnel"):
    return ORDER_NOTE if order_source == "funnel" else STATISTICS_NOTE


class _MissingOrderInput(Exception):
    """An explicit unavailable dependency; never catch unrelated arithmetic errors."""


def _d(a, b):
    return a / b if b else 0


def periods(yesterday: date) -> dict:
    """Окна колонок как в эталоне (TODAY()-1 = yesterday)."""
    today = yesterday + timedelta(days=1)
    wd = today.isoweekday()                                                                 
    w_end = today - timedelta(days=wd)
    w_beg = w_end - timedelta(days=6)
    m_beg = yesterday.replace(day=1)
    j_end = m_beg - timedelta(days=1); j_beg = j_end.replace(day=1)
    k_end = j_beg - timedelta(days=1); k_beg = k_end.replace(day=1)
    f_beg = m_beg if yesterday.day > 14 else yesterday - timedelta(days=14)
    return {"C": (yesterday, yesterday), "D": (yesterday - timedelta(days=1), yesterday - timedelta(days=1)),
            "F": (w_beg, w_end), "G": (w_beg - timedelta(days=7), w_end - timedelta(days=7)),
            "I": (m_beg, yesterday), "J": (j_beg, j_end), "K": (k_beg, k_end), "M": (f_beg, yesterday)}


def _buyout_window(p_from, p_to):
    end = p_to - timedelta(days=p_to.isoweekday() % 7)
    return (end - timedelta(days=27) if (p_to-p_from).days < 27 else p_from), end


def _buyout_pct(weekly: list[dict], p_from: date, p_to: date) -> float:
    """R14: доля выкупа по отчёту реализации за полные отчётные недели."""
    d_from, d_to = _buyout_window(p_from, p_to)
    to_c = sum(float(w["deliveries"] or 0) for w in weekly if w["date_from"] >= d_from and w["date_to"] <= d_to)
    fr_c = sum(float(w["returns"] or 0) for w in weekly if w["date_from"] >= d_from and w["date_to"] <= d_to)
    return _d(to_c - fr_c, to_c)


def _profit_inputs(regime, vat_rate):
    inputs = {"f_orders": "количество заказов из воронки", "f_orders_sum": "сумма заказов из воронки",
              "f_cost_orders": "себестоимость на дату заказа", "f_commission_offer_orders": "комиссия WB",
              "f_logistics_orders": "стоимость логистики"}
    if regime in ("УСН доход", "УСН доходы-расходы"):
        inputs["f_orders_sum_spp"] = "цена после СПП из статистики или с витрины того же артикула и дня"
    if vat_rate > 0:
        inputs.update(f_vat_orders="НДС с заказов", f_vat_deduct_orders="НДС к вычету")
    return inputs


def _track_daily_profit(rows, inputs, coverage, daily_inputs=None):
    """Keep the operands of row 35 together for complete SKU-days only."""
    fields = (*funnel_orders.KEYS, "ads_upd", "storage", "acceptance_sum", "showcase_orders")
    for row in rows:
        day = row["day"]
        if day not in coverage:
            coverage[day] = {"sums": {}, "reasons": Counter(), "examples": []}
        bucket = coverage[day]
        required = daily_inputs(day) if daily_inputs else inputs
        missing = [key for key in required if row.get(key) is None]
        if missing:
            if row.get("nm_id") is not None:
                bucket["reasons"].update(missing)
                examples = bucket["examples"]
                examples.append((row.get("f_orders") or 0, row["nm_id"], missing))
                examples.sort(key=lambda item: (-item[0], item[1]))
                del examples[5:]
        else:
            totals = bucket["sums"]
            for key in fields:
                v = row.get(key)
                if v:
                    totals[key] = totals.get(key, 0) + Decimal(str(v))
                elif v is not None:
                    totals.setdefault(key, 0)
        yield row


def _profit_period(coverage, start, end):
    """Combine covered operands before applying period-specific buyout, tax and forecast."""
    sums, reasons, examples = {}, Counter(), []
    for day, bucket in coverage.items():
        if start <= day <= end:
            for field, value in bucket["sums"].items():
                sums[field] = sums.get(field, 0) + value
            reasons.update(bucket["reasons"])
            examples.extend((qty, nm, missing, day) for qty, nm, missing in bucket["examples"])
                                                                                           
    selected = {}
    for example in sorted(examples, key=lambda x: (-x[0], -x[3].toordinal(), x[1])):
        selected.setdefault(example[1], example)
        if len(selected) == 5:
            break
    return sums, reasons, selected.values()


def compute(c, shop: int, yesterday: date | None = None, nm_ids: list[int] | None = None, custom: dict | None = None,
            *, funnel_first: bool = False, order_source: str = "funnel", daily_profit_details: bool = False, monthly: bool = False) -> dict:
    """custom — свои окна {"имя": (с, по)} вместо колонок листа.

    funnel_first — расчёт для дашбордов и Главной WB; order_source выбирает
    основу экономики заказов. В дополнительных строках воронки пропуски null.
    Номера финансовых строк сохраняются для вызывающих отчётов.
    """
    if order_source not in ("funnel", "statistics"):
        raise ValueError("Unknown dashboard order source")
    use_funnel = funnel_first and order_source == "funnel"
    yesterday = yesterday or today_msk() - timedelta(days=1)
    P = custom or periods(yesterday)
    lo = min(v[0] for v in P.values())
                                                                                               
    from ..agg import buyout, real_week
    bp_orders = buyout.for_nms(c, shop, nm_ids) if buyout.needed(c, shop) else None
    weekly = []
    if bp_orders is None:
        windows = [_buyout_window(a, b) for a, b in P.values()]
        first, last = min(a for a, _ in windows), max(b for _, b in windows)
        weekly = [{**w, "date_from": date.fromisoformat(w["date_from"]), "date_to": date.fromisoformat(w["date_to"])}
                  for w in real_week.weekly_deliveries(c, shop, nm_ids, first, last) if w["date_from"]]
    from .. import vat as wb_vat
    hi = max(v[1] for v in P.values())
    history = wb_vat.timeline(c, shop, max(hi, yesterday))
    tax = wb_vat.at(history, yesterday, wb_vat.EMPTY) if history else wb_vat.EMPTY
    regime = tax["regime"]
    segments = {col: wb_vat.intervals(history, start, end) for col, (start, end) in P.items()}
    ranges = dict(P)
    for col, parts in segments.items():
        if len(parts) > 1:
            ranges.update({(col, i): (a, b) for i, (a, b, _) in enumerate(parts)})
    source = nm_day.iter_cached(c, shop, lo, hi, nm_ids)
    has_vat = any(t.get("vat_rate") for parts in segments.values() for _, _, t in parts)
    dated = any(t.get("vat_mode") for t in history)
    inputs = _profit_inputs(regime, has_vat) if use_funnel else {}
    if dated:
        inputs.update(_profit_inputs("УСН доход", True))

    from functools import lru_cache

    @lru_cache(None)
    def daily_inputs(day):
        t = wb_vat.at(history, day)
        if not t.get("vat_mode"):
            return _profit_inputs(t["regime"], t["vat_rate"])
        required = _profit_inputs(t["regime"], 0)
        if wb_vat.fractions(t)[0]:
            required["f_orders_sum_spp"] = inputs["f_orders_sum_spp"]
        return required

    coverage = {}
    if daily_profit_details and (not use_funnel or not custom or any(a != b for a, b in P.values())):
        raise ValueError("Daily profit details require individual funnel dashboard days")
    if funnel_first:
        source = funnel_orders.report_rows(c, shop, lo, hi, nm_ids, source)
        costs = funnel_orders.cost_history(c, shop, hi, nm_ids) if use_funnel else {}
        source = funnel_orders.finance_rows(c, shop, source, costs, vat_enabled=has_vat, financial=use_funnel)
        if use_funnel and (daily_profit_details or monthly or not custom):
            source = _track_daily_profit(source, inputs, coverage, daily_inputs if dated else None)
        sums = funnel_orders.sum_strict(source, ranges)
    else:
        sums = _period_sums(source, ranges)
    row_map = ({n: (lab, fmt, fn) for n, lab, fmt, fn in dashboard_rows(order_source)}
               if funnel_first else ROW)

    def calculate(col, total, a, b, only_profit=False, setting=None):
        parts = segments[col] if setting is None else []
        t = setting or parts[-1][2]
        regime, rate = t["regime"], float(t["rate"])
        vat_rate, vat_wb = float(t["vat_rate"]), float(t["vat_deduct_wb"])
        explicit = t.get("vat_mode")
        output, purchase, services = wb_vat.fractions(t)
        k = 1.0
        if col == "M":                                             
            k = calendar.monthrange(b.year, b.month)[1] / ((b - a).days + 1)
        vals: dict[int, float] = {}

        def S(key):
            if funnel_first and key in funnel_orders.KEYS and total.get(key) is None:
                raise _MissingOrderInput
            return k * float(total.get(key, 0))

        def R(n, vals=vals):
            if n not in vals:
                try:
                    vals[n] = ev(n)
                except _MissingOrderInput:
                    vals[n] = None
            if vals[n] is None:
                raise _MissingOrderInput
            return vals[n]

        def ev(n, S=S, R=R, a=a, b=b):
            f = row_map[n][2]
            if explicit:
                if n == 33:
                    return -R(17) * output if output else 0
                if n == 34:
                    return R(22) * purchase - (R(20) + R(21) + R(27) + R(23)) * services
                if n == 61:
                    return -R(40) * output
                if n == 62:
                    return R(50) * purchase - (R(44) + R(49) + R(55) + R(52)) * services
                if n == 73:
                    return R(71) * purchase
                if n == 81:
                    return R(61) + R(72)
            if f == "buyout_pct":
                return bp_orders if bp_orders is not None else _buyout_pct(weekly, a, b)
            if f == "tax_orders":
                if regime == "УСН доход":
                    return -rate * (R(17) + R(33))
                if regime == "УСН доходы-расходы":
                    base = R(18) + R(23) + R(27) + R(33)
                    if explicit:
                        return -max(rate * (base + R(34)), (R(17) + R(33)) * .01)
                    return -(rate * base if rate * base > R(17) * 0.01 else R(17) * 0.01)
                if regime in ("ОСНО", "ОСНО ИП (НДФЛ)"):
                    return _income_tax_estimate(R(18) + R(23) + R(27) + R(33) + R(34), regime, rate)
                return 0.0
            if f == "vat_deduct_orders":
                return S("f_vat_deduct_orders" if use_funnel else "vat_deduct_orders") * R(14) + ((R(20) + R(21) + R(27) + R(23)) * vat_wb / (1 + vat_wb) * -1 if vat_rate >= 0.10 else 0)
            if f in ("tax_buyouts", "tax_returns"):
                ret = R(70) if f == "tax_returns" else 0
                vat = R(81) if f == "tax_returns" else R(61)
                if regime == "УСН доход":
                    return -rate * (R(40) + vat + (R(44) if R(44) > 0 else 0) + ret)
                if regime == "УСН доходы-расходы":
                    profit = (R(76) if f == "tax_returns" else R(47)) + R(55) + R(52) + vat
                    if explicit:
                        profit += R(82) if f == "tax_returns" else R(62)
                    floor = (R(40) + vat + ((R(44) if R(44) > 0 else 0) + ret if f == "tax_returns" else 0)) * 0.01
                    return -(max(rate * profit, floor) if profit > 0 else 0)
                if regime in ("ОСНО", "ОСНО ИП (НДФЛ)"):
                    base = (R(76) if f == "tax_returns" else R(47)) + R(55) + R(52) + vat
                    base += R(82) if f == "tax_returns" else R(62)
                    return _income_tax_estimate(base, regime, rate)
                return 0.0
            if f == "vat_deduct_buyouts":
                return S("vat_deduct_buyouts") + ((R(44) + R(49) + R(55) + R(52)) * vat_wb / (1 + vat_wb) * -1 if vat_rate >= 0.10 else 0)
            if f == "vat_deduct_returns":
                return R(62) + R(73)
            return f(S, R)

        if len(parts) > 1:
                                                                               
                                                                            
            taxes = []
            for i, (start, end, part_setting) in enumerate(parts):
                subtotal = _profit_period(coverage, start, end)[0] if only_profit else sums[col, i]
                if not any(value is not None for value in subtotal.values()):
                    continue
                taxes.append(calculate(col, subtotal, a, b, only_profit, part_setting))
            if taxes:
                for n in ((32, 33, 34) if only_profit else (32, 33, 34, 60, 61, 62, 72, 73, 80, 81, 82)):
                    values = [part.get(n) for part in taxes]
                    vals[n] = sum(values) if None not in values else None
        for n in (35, 36) if only_profit else row_map:
            if row_map[n][2] is not None:
                try:
                    R(n)
                except _MissingOrderInput:
                    pass
        return vals

    cols = {col: calculate(col, sums[col], *bounds) for col, bounds in P.items()}
    if monthly:
        for col in P:
            amounts = sums[col]
            if amounts.get("nm_id") is None and amounts.get("f_orders") is None:
                cols[col] = dict.fromkeys(cols[col])
    partial = {}
    gaps = {}
    breakdown = {}
    if use_funnel:
        for col in P:
            parts = cols[col]
            if cols[col][35] is None:
                total = sums[col]
                if total.get("f_orders") is None or total.get("f_orders_sum") is None:
                    gaps[col] = ["полный дневной отчёт о заказах из воронки WB"]
                else:
                    gaps[col] = [label for key, label in inputs.items() if total.get(key) is None]
                    if has_vat and total.get("f_orders_sum_spp") is None and total.get("f_vat_orders") is None:
                        if "f_orders_sum_spp" not in inputs:
                            gaps[col].append("цена после СПП для расчёта НДС")
                    if coverage:
                        covered, reasons, examples = _profit_period(coverage, *P[col])
                        known = int(covered.get("f_orders", 0))
                        count = int(total["f_orders"])
                        info = {"known": known, "total": count, "value": None, "pct": None,
                                "examples": [{"nm_id": nm, "orders": int(qty), "day": str(day),
                                              "missing": [inputs[k] for k in keys]}
                                             for qty, nm, keys, day in examples],
                                "reasons": [{"label": inputs[k], "products": v} for k, v in reasons.items()]}
                        if 0 < known < count:
                            values = calculate(col, covered, *P[col], only_profit=True)
                            parts = values
                            info["value"] = rounded(values[35], 2)
                            if values.get(15):
                                info["pct"] = rounded(values[36], 4)
                        partial[col] = info
            if daily_profit_details and parts[35] is not None:
                                                                                                     
                breakdown[col] = {key: rounded(parts[n], 2) for key, n in (
                    ("gross", 12), ("expected", 15), ("commission", 20), ("logistics", 21),
                    ("cost", 22), ("ads", 23), ("other", 27), ("tax", 30))}
                breakdown[col]["qty"] = partial[col]["known"] if col in partial else int(parts[13])
                breakdown[col]["showcase"] = int(coverage.get(P[col][0], {}).get("sums", {}).get("showcase_orders", 0))
    if custom:
        return {"profit_gaps": gaps, "profit_coverage": partial, "order_breakdown": breakdown,
                "periods": {k: [str(v[0]), str(v[1])] for k, v in P.items()},
                "values": {col: {n: cols[col][n] for n in cols[col]} for col in P}, "tax": regime}

    def change(x, y, n):
        if cols[x][n] is None or cols[y][n] is None:
            return None
        if n in RATIO:
            return cols[x][n] - cols[y][n]
        return _d(cols[x][n], cols[y][n]) - 1 if cols[y][n] else 0

    out = []
    for n, lab, fmt, f in dashboard_rows(order_source) if funnel_first else ROWS:
        row = {"row": n, "label": lab, "fmt": fmt}
        if f is not None:
            for col in P:
                row[col] = rounded(cols[col][n], 4 if fmt == "pct" else 2)
            row["E"] = rounded(change("C", "D", n), 4)
            row["H"] = rounded(change("F", "G", n), 4)
            row["L"] = rounded(change("J", "K", n), 4)
            row["N"] = rounded(change("M", "J", n), 4)
        out.append(row)
    return {"periods": {k: [str(v[0]), str(v[1])] for k, v in P.items()}, "rows": out, "tax": regime,
            "profit_gaps": gaps, "profit_coverage": partial}


def rounded(value, digits):
    return round(value, digits) if value is not None else None


def _income_tax_estimate(base: float, regime: str, rate: float) -> float:
    """Operational estimate for this period; factual YTD NDFL is in PnL."""
    from .pnl_real import ndfl
    return -ndfl(max(0.0, base)) if regime == "ОСНО ИП (НДФЛ)" else -rate * max(0.0, base)


def _period_sums(rows, periods):
    """Sum the same fields in the same row order without retaining article/day rows.

    Compensated float addition preserves Python 3.12 sum() precision, including
    cancellation in return/refund amounts. Integer-only fields remain integers.
    """
    totals = {col: {} for col in periods}
    corrections = {col: {} for col in periods}
    for row in rows:
                                                                                 
                                                                                        
        fields = [(key, float(value) if isinstance(value, Decimal) else value)
                  for key, value in row.items() if isinstance(value, (int, float, Decimal))]
        for col, (start, end) in periods.items():
            if not start <= row["day"] <= end:
                continue
            acc, low = totals[col], corrections[col]
            for key, value in fields:
                old = acc.get(key, 0)
                new = old + value
                if isinstance(new, float):
                    low[key] = low.get(key, 0.) + ((old - new) + value if abs(old) >= abs(value) else (value - new) + old)
                acc[key] = new
    for col, low in corrections.items():
        for key, correction in low.items():
            if correction and math.isfinite(correction):
                totals[col][key] += correction
    return totals
