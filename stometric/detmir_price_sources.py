"""Датированные цены из загрузок магазина и его закрытого файлового архива."""
from datetime import date
from functools import lru_cache
from pathlib import Path

from psycopg.types.json import Jsonb
from . import detmir_import
from .cost_import import CostImportError

ARCHIVE = Path(__file__).resolve().parents[1] / 'data' / 'detmir-prices'

                                                                               
PRICE_HISTORY = """
price_history AS (
    SELECT product_id,variant,valid_from,price,base_price,discount_pct,1 AS priority
    FROM dm_sale_prices WHERE account_id=%(shop)s
    UNION ALL
    SELECT product_id,variant,valid_from,price,base_price,discount_pct,0
    FROM jsonb_to_recordset(%(archived_prices)s) p(product_id bigint,variant text,
        valid_from date,price numeric,base_price numeric,discount_pct numeric)
)
"""

                                                                                   
DISCOUNT_PCT = """coalesce(h.discount_pct, CASE
    WHEN h.price BETWEEN 0 AND h.base_price THEN round(100*(1-h.price/nullif(h.base_price,0)),2)
    WHEN h.price IS NULL AND p.discounted_price BETWEEN 0 AND p.base_price
    THEN round(100*(1-p.discounted_price/nullif(p.base_price,0)),2) END)"""


@lru_cache(maxsize=32)
def _load(path, modified, size):
    if not 0 < size <= 8_000_000:
        raise CostImportError('Проверь размер архивного файла цен ДМ')
    return detmir_import.parse(path.read_bytes(),path.name,'price',details=True)


def archived(c, shop):
    folder = ARCHIVE / str(int(shop))
    if not folder.is_dir():
        return [], []
    account = c.execute("SELECT workspace_id FROM accounts WHERE id=%s AND marketplace='detmir'",(shop,)).fetchone()
    if not account:
        return [], []
    folder = folder / str(account['workspace_id'])
    prices, history = [], []
    for dated in sorted(folder.glob('????-??-??')):
        day = date.fromisoformat(dated.name)
        files = list(dated.glob('*.xlsx'))
        if len(files) != 1:
            raise CostImportError('Для даты архива ДМ нужен один файл цен')
        path = files[0]
        stat = path.stat()
        lines = _load(path, stat.st_mtime_ns, stat.st_size)
        updates, missing = detmir_import.resolve(c,shop,'price',lines)
        for (pid,variant),(price,base,pct) in updates.items():
            prices.append(dict(product_id=pid,variant=variant,valid_from=day.isoformat(),
                               price=str(price),base_price=str(base) if base is not None else None,
                               discount_pct=str(pct) if pct is not None else None))
        detail = 'Архив магазина' + (f' · не сопоставлено строк: {len(missing)}' if missing else '')
        history.append(dict(file_name=path.name,kind='Цены и скидки',effective_day=day,
                            positions=len(updates),source=detail,uploaded=None))
    return prices, history


def price_args(c, args):
    prices,_ = archived(c,args['shop'])
    return {**args,'archived_prices':Jsonb(prices)}
