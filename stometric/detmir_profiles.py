"""Датированная привязка товара к тарифной группе и габаритам упаковки ДМ."""
from decimal import Decimal, InvalidOperation
from .cost_import import CostImportError
from .detmir_import import PRICE_KEYS, resolve


def _positive(value, line):
    if value in ('', None):
        return None
    try:
        n = Decimal(str(value).strip().replace(',','.'))
        if n.is_finite() and 0 < n < 10**8:
            return n
    except InvalidOperation:
        pass
    raise CostImportError(f'Проверь габариты упаковки в строке {line}')


def parse(sheets):
    for sheet in sheets:
        for index,row in enumerate(sheet[:15]):
            cols={str(v).strip().lower():j for j,v in enumerate(row) if v is not None}
            keys=[(j,PRICE_KEYS[k]) for k,j in cols.items() if k in PRICE_KEYS]
            if not keys or not ('тарифная категория' in cols or 'категория' in cols):
                continue
            result=[]
            for n,values in enumerate(sheet[index+1:],index+2):
                def cell(*labels):
                    return next((values[cols[k]] for k in labels if k in cols and cols[k]<len(values)
                                 and values[cols[k]] not in ('',None)),None)
                ids=[(k,str(values[j]).strip()) for j,k in keys if j<len(values) and values[j] not in ('',None)]
                category=cell('тарифная категория','категория')
                if not category and not any(cell(k) is not None for k in ('отдел','подотдел','вес, кг','вес упаковки, кг','объём, л','объем, л','объём упаковки, л','длина, см','длина упаковки, см')):
                    continue
                if not category or not ids:
                    raise CostImportError(f'Для строки {n} укажи товар и категорию ДМ')
                path = str(category).strip()
                for label in ('отдел','подотдел'):
                    part=cell(label)
                    if part is not None:
                        if label=='подотдел' and cell('отдел') is None:
                            raise CostImportError(f'В строке {n} укажи отдел для подотдела')
                        path += ' / '+str(part).strip()
                kg=_positive(cell('вес упаковки, кг','вес, кг'),n)
                litres=_positive(cell('объём упаковки, л','объём, л','объем, л'),n)
                if litres is None:
                    edges=[_positive(cell(k+' упаковки, см',k+', см'),n) for k in ('длина','ширина','высота')]
                    if all(edges):
                        litres=edges[0]*edges[1]*edges[2]/1000
                result.append((ids,(path,kg,litres)))
            if not result:
                raise CostImportError('В файле категорий и упаковок нет товаров')
            return result
    return None


def parents(path):
    parts=path.split(' / ')
    return [' / '.join(parts[:i]) for i in range(1,len(parts)+1)]


def process(c,shop,day,lines,apply):
    updates,missing=resolve(c,shop,'profile',lines)
    if missing:
        raise CostImportError('Не удалось сопоставить товары с каталогом: '+', '.join(missing[:10]))
                                                                                          
    available=set()
    for r in c.execute('SELECT path FROM dm_tariffs JOIN dm_tariff_for(%s,%s) USING(scope_id,version)',(shop,day)).fetchall():
        available.update(parents(r['path']))
    for path,_,_ in updates.values():
        if path not in available:
            raise CostImportError(f'В тарифе на {day:%d.%m.%Y} нет категории «{path}»')
    if apply:
        for (pid,variant),(path,kg,litres) in sorted(updates.items()):
            c.execute("""INSERT INTO dm_product_tariffs(account_id,product_id,variant,valid_from,path,weight_kg,litres)
                  VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(account_id,product_id,variant,valid_from) DO UPDATE SET
                  path=excluded.path,item_group=CASE WHEN dm_product_tariffs.path=excluded.path THEN dm_product_tariffs.item_group END,
                  weight_kg=coalesce(excluded.weight_kg,dm_product_tariffs.weight_kg),litres=coalesce(excluded.litres,dm_product_tariffs.litres)""",
                  (shop,pid,variant,day,path,kg,litres))
    return len(updates)
