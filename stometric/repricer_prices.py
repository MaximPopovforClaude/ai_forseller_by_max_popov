"""Read-only, SKU-specific WB price evidence used by the repricer."""
from decimal import Decimal, InvalidOperation

from . import cards
from .wb import WBError


def price_from_good(good):
    if good.get("currencyIsoCode4217") != "RUB" or good.get("editableSizePrice"):
        return None
    try:
        sizes = {(Decimal(str(s["price"])), Decimal(str(s["discountedPrice"]))) for s in good["sizes"]}
        if len(sizes) != 1:
            return None
        base, seller = sizes.pop()
        discount = Decimal(str(good["discount"]))
        if not (0 < base <= 100_000_000 and base == int(base) and 0 <= discount < 100
                and discount == int(discount) and seller > 0 and seller == (base*(100-discount)/100)):
            return None
        return int(base), int(discount), float(seller)
    except (ValueError, KeyError, InvalidOperation, TypeError):
        return None


def read(c, shop, path, params):
    wb = cards._wb(c, shop)
    try:
        result = wb.call("prices", path, params=params, archive_response=False, max_wait=8)
    finally:
        wb.http.close()
    if not isinstance(result, dict) or result.get("error") or not isinstance(result.get("data"), dict):
        raise WBError("WB не подтвердил данные о цене")
    return result["data"]


def live(c, shop, nm):
    data = read(c, shop, "/api/v2/list/goods/filter", {"limit":1,"filterNmID":nm})
    goods = [g for g in data.get("listGoods") or [] if g.get("nmID") == nm]
    return price_from_good(goods[0]) if len(goods) == 1 else None
