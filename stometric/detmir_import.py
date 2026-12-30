"""Датированные цены и себестоимость по строковым ключам каталога ДМ."""
import csv
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from .cost_import import CostImportError, _rows_of

HEADERS = {'штрихкод':'barcode','штрихкоды':'barcode','sku':'sku','код дм':'product_code','артикул':'article',
           'артикул продавца':'article','id товара':'product_id','id дм':'product_id'}
PRICE_KEYS = {**HEADERS, 'article_number':'article', 'product_code':'product_code', 'product_id':'product_id'}
RETAIL_PRICE = 'розничная цена (со скидкой), ₽'


def parse(raw,name,kind,*,details=False):
    try:
        sheets=_rows_of(raw,name)
    except (csv.Error,UnicodeError,ValueError) as exc:
        raise CostImportError('Не удалось прочитать файл XLSX или CSV') from exc
    return parse_rows(sheets,kind,details=details)


def _optional_number(row, index, line, maximum):
    if index is None or index >= len(row) or row[index] in (None,''):
        return None
    try:
        number = Decimal(str(row[index]).strip().replace(' ','').replace(',','.'))
        if not number.is_finite() or not 0 <= number <= maximum or number != number.quantize(Decimal('.0001')):
            raise ValueError()
        return number
    except (InvalidOperation,ValueError) as exc:
        raise CostImportError(f'Проверь цену и скидку в строке {line}') from exc


def parse_rows(sheets,kind,*,details=False):
    targets={'cost':{'себестоимость','себестоимость, ₽','cost'},
             'price':{'цена со скидкой','цена со скидкой, ₽',RETAIL_PRICE,'sale_price'}}
    headers = PRICE_KEYS if kind == 'price' else HEADERS
    for sheet in sheets:
        for i,row in enumerate(sheet[:15]):
            cells=[str(v or '').lower().strip() for v in row]
            keys=[(k,headers[v]) for k,v in enumerate(cells) if v in headers]
            col=next((k for k,v in enumerate(cells) if v in targets[kind]),None)
            if col is None or not keys:
                continue
            base_col = next((j for j,h in enumerate(cells) if h in
                            {'base_price','розничная цена (без скидки), ₽','базовая цена, ₽'}),None)
            discount_col = next((j for j,h in enumerate(cells) if h in
                                {'sale_percent','текущая скидка,%','скидка, %'}),None)
            lines=[]
            for n,r in enumerate(sheet[i+1:],i+2):
                if col>=len(r) or r[col] in (None,''):
                    continue
                                                                                                        
                if (kind == 'price' and n <= i+3 and
                    str(r[col]).strip().lower() in (RETAIL_PRICE, 'текущая цена при продаже товара со скидкой') and
                    any(str(r[j]).strip().lower() == 'код дм' for j,key in keys if key == 'product_code' and j < len(r))):
                    continue
                try:
                    value=Decimal(str(r[col]).replace(' ','').replace('\xa0','').replace(',','.'))
                    if not value.is_finite() or value < 0 or value >= 10**12 or (kind=='price' and not value) or value!=value.quantize(Decimal('.01')):
                        raise ValueError()
                except (InvalidOperation,ValueError) as exc:
                    raise CostImportError(f'Проверь сумму в строке {n}') from exc
                ids=[(k,str(r[j]).strip()) for j,k in keys if j<len(r) and r[j] not in ('',None)]
                if details and kind == 'price':
                    base = _optional_number(r,base_col,n,10**12)
                    discount = _optional_number(r,discount_col,n,100)
                    if base == 0:
                        raise CostImportError(f'Проверь базовую цену в строке {n}')
                    value = (value,base,discount)
                lines.append((ids,value))
            if lines:
                return lines
    raise CostImportError('Нужны штрихкод, SKU или артикул и столбец «Себестоимость» или «Цена со скидкой, ₽»')


def resolve(c,shop,kind,lines):
    records=c.execute("""SELECT DISTINCT ON(product_id,variant) product_id,variant,sku,product_code,article,barcodes
       FROM dm_catalog_prices WHERE account_id=%s ORDER BY product_id,variant,day DESC""",(shop,)).fetchall()
    lookup=defaultdict(set)
    identities={}
    for r in records:
        pair=(r['product_id'],r['variant'])
        identities[pair]=r
        for key in ('sku','product_code','product_id','article'):
            if r[key] is not None:
                lookup[key,str(r[key])].add(pair)
        for code in (r['barcodes'] or '').split(', '):
            if code: lookup['barcode',code].add(pair)
    updates={}
    unknown=[]
    for ids,value in lines:
                                                                                                               
        matches=[lookup[key] for key in ids if lookup[key] or key[0] in ('barcode','sku','product_id')]
        pairs=set.intersection(*matches) if matches else set()
        if len(pairs)!=1:
            unknown.append(' / '.join(v for _,v in ids))
            continue
        pair=pairs.pop()
        if kind in ('price','profile') and any(key in ('article','product_code') and identities[pair][key] not in (None,'')
                                   and str(identities[pair][key]) != supplied for key,supplied in ids):
            unknown.append(' / '.join(v for _,v in ids))
            continue
        if pair in updates and updates[pair]!=value:
            raise CostImportError('Для одного товара и размера в файле указаны разные значения')
        updates[pair]=value
    return updates,unknown


def apply(c,shop,kind,day,lines):
    updates,unknown = resolve(c,shop,kind,lines)
    return save(c,shop,kind,day,updates,unknown)


def save(c,shop,kind,day,updates,unknown):
    same = 0
    for (pid,variant),value in sorted(updates.items()):
        if kind=='cost':
            c.execute("""INSERT INTO dm_fbo_costs(account_id,product_id,variant,valid_from,cost,expenses)
               VALUES(%s,%s,%s,%s,%s,(SELECT expenses FROM dm_fbo_costs WHERE account_id=%s AND product_id=%s
               AND variant=%s AND valid_from<=%s ORDER BY valid_from DESC LIMIT 1))
               ON CONFLICT(account_id,product_id,variant,valid_from) DO UPDATE SET cost=excluded.cost""",
               (shop,pid,variant,day,value,shop,pid,variant,day))
        else:
            price,base,discount = value if isinstance(value,tuple) else (value,None,None)
            saved=c.execute("""INSERT INTO dm_sale_prices(account_id,product_id,variant,valid_from,price,base_price,discount_pct)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(account_id,product_id,variant,valid_from)
                DO UPDATE SET price=excluded.price,base_price=excluded.base_price,discount_pct=excluded.discount_pct
                WHERE (dm_sale_prices.price,dm_sale_prices.base_price,dm_sale_prices.discount_pct)
                   IS DISTINCT FROM (excluded.price,excluded.base_price,excluded.discount_pct) RETURNING price""",
                (shop,pid,variant,day,price,base,discount)).fetchone()
            if saved is None:
                same += 1
    return dict(updated=len(updates)-same,same=same,unknown=len(unknown),unknown_list=unknown[:10],bad=0,valid_from=day,by='каталогу ДМ')
