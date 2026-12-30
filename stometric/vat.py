"""Настройки НДС WB. Старые записи без vat_mode остаются в прежнем режиме."""
from datetime import date, timedelta

USN = ("УСН доход", "УСН доходы-расходы")
REGIMES = (*USN, "ОСНО", "ОСНО ИП (НДФЛ)")
MODES = {"purchase": "Только при закупке", "sale": "Только при продаже", "both": "При закупке и продаже"}
EMPTY = dict(regime="Другая СНО", rate=0, vat_rate=0, vat_deduct_wb=0, cost_vat=False)


def at(history, day, default=None):
    """История по возрастанию. Новую настройку никогда не переносим назад."""
    day = str(day or "")
    for setting in reversed(history):
        if str(setting.get("valid_from") or "") <= day:
            return setting
    if history:
        return EMPTY if history[0].get("vat_mode") else history[0]
    return default if default is not None else EMPTY


def eligible(regime, rate):
    return regime in REGIMES and float(rate) in (.10, .20, .22)


def validate(t):
    mode = t.get("vat_mode")
    purchase = t.get("purchase_vat_rate")
    if mode is None:
        if purchase is not None:
            raise ValueError("Укажите, где учитывать НДС")
        return
    if mode not in MODES or t["regime"] not in REGIMES:
        raise ValueError("Проверьте режим учёта НДС")
    if mode != "sale" and not eligible(t["regime"], t["vat_rate"]):
        raise ValueError("Для вычета входного НДС нужна общая ставка. При 5% и 7% НДС остаётся в стоимости закупки.")
    if mode == "sale" and (t["vat_deduct_wb"] or purchase is not None):
        raise ValueError("Для НДС только при продаже вычет по закупке и услугам WB отключён")
    if mode != "sale" and t["cost_vat"]:
        if purchase is None or not 0 < purchase <= .30:
            raise ValueError("Укажите ставку НДС из документов закупки, от 0 до 30% без нуля")
    elif purchase is not None:
        raise ValueError("Ставка закупки указана без вычета по товару")
    if mode == "purchase" and not (t["cost_vat"] or t["vat_deduct_wb"]):
        raise ValueError("Для закупки укажите НДС поставщика или вычет WB")


def share(rate):
    r = float(rate or 0)
    return r / (1 + r)


def fractions(t):
    """Доли НДС внутри сумм с налогом по продаже, закупке, услугам WB."""
    mode = t.get("vat_mode")
    rate = float(t.get("vat_rate") or 0)
    output = 0.0 if mode == "purchase" else share(rate)
    if mode:
        if mode == "sale" or not eligible(t["regime"], rate):
            return output, 0.0, 0.0
        purchase = t.get("purchase_vat_rate")
    else:
        if "УСН" in t["regime"]:
            return output, 0.0, 0.0
        purchase = rate
    return output, share(purchase) if t.get("cost_vat") else 0.0, share(t.get("vat_deduct_wb"))


def description(t):
    label = t["regime"]
    if label != "ОСНО ИП (НДФЛ)":
        label += f' {100*float(t["rate"]):g}%'
    label += f' · НДС {100*float(t["vat_rate"]):g}%'
    if t.get("vat_mode"):
        label += " · " + MODES[t["vat_mode"]].lower()
        if t.get("purchase_vat_rate"):
            label += f' · поставщик {100*float(t["purchase_vat_rate"]):g}%'
        elif t.get("cost_vat"):
            label += ' · закупка с НДС без вычета'
    elif t.get("cost_vat") and "УСН" not in t["regime"]:
        label += " · закупка с НДС"
    if fractions(t)[2]:
        label += f' · вычет WB {100*float(t["vat_deduct_wb"]):g}%'
    return label


def timeline(c, shop, end):
    rows = c.execute("SELECT * FROM tax_settings WHERE account_id=%s AND valid_from<=%s ORDER BY valid_from",
                     (shop, end)).fetchall()
    return [t for t in rows if str(t.get("valid_from", "")) <= str(end)]


def intervals(history, start, end):
    """Split only when the shop opted into the new dated VAT settings."""
    if not any(t.get("vat_mode") for t in history):
        return [(start, end, history[-1] if history else EMPTY)]
    cuts = [date.fromisoformat(str(t["valid_from"])) for t in history if str(start) < str(t["valid_from"]) <= str(end)]
    starts = [start, *cuts]
    ends = [*(d - timedelta(days=1) for d in cuts), end]
    return [(a, b, at(history, a)) for a, b in zip(starts, ends)]


def sale_tax(t, paid, profit, cost, fees):
    """Signed operating taxes on buyouts. Input expenses are positive gross sums."""
    output, purchase, services = fractions(t)
    accrued = paid * output
    balance = cost * purchase + fees * services - accrued
    base = paid - accrued if t["regime"] == "УСН доход" else max(0.0, profit + balance)
    return balance - float(t["rate"]) * base
