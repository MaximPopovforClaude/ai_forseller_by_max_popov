"""Датированные условия ДМ для выбранного магазина."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

from psycopg.types.json import Jsonb
from .cost_import import CostImportError

SHEETS = ('Новые тарифы', 'Хранение', 'Бесплатное хранение')
DATE = r'\b\d{2}\.\d{2}\.(?:\d{4}|\d{2})\b'


def _date(value):
    return datetime.strptime(value, '%d.%m.%Y' if len(value) == 10 else '%d.%m.%y').date()


def _label(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError()
    return value.strip()


def _rate(value, *, integer=False):
    number = Decimal(str(value).replace(',', '.'))
    if not number.is_finite() or not 0 <= number < 10**9 or (integer and number != int(number)):
        raise ValueError()
    return int(number) if integer else str(number)


def parse(sheets):
    try:
        rates, storage, free = [sheets[name] for name in SHEETS]
        versions = [re.findall(DATE,_label(sheet[0][13])) for sheet in (rates,storage)]
        if len(versions[0]) != 1 or versions[0] != versions[1]:
            raise CostImportError('Проверь даты новых тарифов и хранения')
        day = _date(versions[0][0])
        if (list(rates[0][:3]) != ['Категория','Отдел','Подотдел'] or
                list(free[0][:4]) != ['Категория','Отдел','Подотдел','Группа'] or
                not all(word in _label(rates[1][idx]).lower() for idx,word in
                        ((13,'вознаграждение'),(14,'обработка'),(17,'доставка'),(20,'возврат')))):
            raise ValueError()
        tariffs = []
        for r in rates[3:]:
            path = ' / '.join(map(_label,r[:3]))
            commission = _rate(r[13])
            if Decimal(commission) > 1:
                raise ValueError()
            processing = list(map(_rate,r[14:17]))
            delivery = list(map(_rate,r[17:20]))
            returns = processing if str(r[20]).strip().lower() == 'равен тарифу за обработку' else list(map(_rate,r[20:23]))
            if any(len(band)!=3 for band in (processing,delivery,returns)):
                raise ValueError()
            tariffs.append(dict(path=path,category=_label(r[0]),commission=commission,processing=processing,
                                delivery=delivery,return_fee=returns))
        stores = []
        for r in storage[4:]:
            for i in (13,17,21):
                stores.append(dict(category=_label(r[0]),warehouse=_label(storage[1][i]),
                                  grace=_rate(r[i],integer=True),turnover_threshold=_rate(r[i+1],integer=True),
                                  per_litre=_rate(r[i+2]),turnover_period=_rate(r[i+3],integer=True)))
        exceptions = []
        for r in free[1:]:
            rule = _label(r[4]).lower()
            match = re.fullmatch(r'храним бесплатно с ('+DATE+r') по ('+DATE+r')(?:, далее согласно действующему тарифу)?\.?',rule)
            if not match or any(r[5:]):
                raise CostImportError('Условия бесплатного хранения изменились. Проверь структуру книги')
            start,end = map(_date,match.groups())
            if start > end:
                raise ValueError()
            exceptions.append(dict(path=' / '.join(map(_label,r[:3])),item_group=_label(r[3]),
                                   first_day=start.isoformat(),last_day=end.isoformat()))
        for rows, keys in ((tariffs,('path',)),(stores,('category','warehouse')),
                           (exceptions,('path','item_group','first_day'))):
            if len({tuple(row[k] for k in keys) for row in rows}) != len(rows):
                raise CostImportError('В книге тарифов есть повторяющиеся условия для одной позиции')
        if not tariffs or not stores:
            raise ValueError()
        return day,(tariffs,stores,exceptions)
    except CostImportError:
        raise
    except (KeyError,IndexError,TypeError,ValueError,InvalidOperation) as exc:
        raise CostImportError('Проверь три листа книги тарифов, заголовки, даты и числовые ставки') from exc


def save(c,shop,day,groups):
    c.execute('INSERT INTO dm_tariff_versions(scope_id,valid_from) VALUES (%s,%s) ON CONFLICT DO NOTHING',(shop,day))
    specs = [
        ('dm_tariffs','path text,category text,commission numeric,processing numeric[],delivery numeric[],return_fee numeric[]'),
        ('dm_storage_rates','category text,warehouse text,grace int,turnover_threshold int,per_litre numeric,turnover_period int'),
        ('dm_storage_exceptions','path text,item_group text,first_day date,last_day date'),
    ]
    for (table,definition),rows in zip(specs,groups):
        columns = ','.join(col.split()[0] for col in definition.split(','))
        c.execute(f'DELETE FROM {table} WHERE scope_id=%s AND version=%s',(shop,day))
        c.execute(f'INSERT INTO {table}(scope_id,version,{columns}) SELECT %s,%s,x.* FROM jsonb_to_recordset(%s) AS x({definition})',
                  (shop,day,Jsonb(rows)))
