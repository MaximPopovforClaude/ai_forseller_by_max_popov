"""Распознавание и учёт документов одного магазина ДМ."""
import csv
from datetime import datetime
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb
from . import detmir_import, detmir_opening, detmir_profiles, detmir_supplies, detmir_tariffs
from .cost_import import CostImportError, open_xlsx

TITLES = {'price':'Цены и скидки','tariffs':'Комиссии и условия','shipment':'Поставка FBO · УПД',
          'opening':'Начальный остаток FBO','profile':'Категории ДМ и упаковка'}
MAX_BYTES = 8_000_000


def sheets_of(raw):
    if not raw or len(raw)>MAX_BYTES:
        raise CostImportError('Выбери непустой файл размером до 8 МБ')
    if raw[:2]!=b'PK':
        try:
            try:
                content = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                content = raw.decode('cp1251')
            dialect = csv.Sniffer().sniff(content[:4000],delimiters=';,\t')
            values = []
            cells = 0
            for row in csv.reader(StringIO(content),dialect):
                cells += len(row)
                if len(values)>=20_010 or len(row)>256 or cells>1_000_000:
                    raise CostImportError('Слишком большая таблица в CSV')
                values.append(row)
        except (UnicodeError,csv.Error) as exc:
            raise CostImportError('Нужен файл XLSX или CSV с заголовками столбцов') from exc
        return {'CSV':values}
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if len(archive.infolist())>1000 or sum(x.file_size for x in archive.infolist())>30_000_000:
                raise CostImportError('Распакованный файл больше допустимого размера')
        book = open_xlsx(BytesIO(raw))
        try:
            sheets = {}
            total = 0
            for sheet in book:
                rows = []
                for n,row in enumerate(sheet.values):
                    total += len(row)
                    if n>=20_010 or len(row)>256 or total>1_000_000:
                        raise CostImportError('Таблица слишком велика для загрузки')
                    if any(v not in (None,'') for v in row):
                        rows.append(row)
                sheets[sheet.title] = rows
            return sheets
        finally:
            book.close()
    except CostImportError:
        raise
    except Exception as exc:
        raise CostImportError('Не удалось открыть книгу XLSX') from exc


def recognize(raw,price_day):
    sheets = sheets_of(raw)
    if set(detmir_tariffs.SHEETS).intersection(sheets):
        day,payload = detmir_tariffs.parse(sheets)
        return 'tariffs',day,payload
    if 'Начальный остаток' in sheets:
        day,payload = detmir_opening.parse(raw)
        return 'opening',day,payload
    invoices = [rows for rows in sheets.values() if any('счет-фактура' in str(v).lower().replace('ё','е')
                for row in rows[:20] for v in row)]
    if invoices:
        if len(invoices)!=1:
            raise CostImportError('Загрузи по одному УПД в файле')
        day,payload = detmir_supplies.parse(invoices[0])
        return 'shipment',day,payload
    if not any(str(v or '').lower().strip() in ('sale_price',detmir_import.RETAIL_PRICE,'цена со скидкой','цена со скидкой, ₽')
               for sheet in sheets.values() for row in sheet[:15] for v in row):
        profiles=detmir_profiles.parse(sheets.values())
        if profiles:
            return 'profile',price_day or datetime.now(ZoneInfo('Europe/Moscow')).date(),profiles
    try:
        prices = detmir_import.parse_rows(sheets.values(),'price',details=True)
    except CostImportError as exc:
        if str(exc).startswith('Нужны штрихкод'):
            raise CostImportError('Формат не распознан. Поддерживаются файлы цен, тарифов, УПД и начальных остатков FBO') from exc
        raise
    return 'price',price_day or datetime.now(ZoneInfo('Europe/Moscow')).date(),prices


def process(c,shop,name,raw,price_day,*,apply):
    kind,day,payload = recognize(raw,price_day)
    digest = sha256(raw).hexdigest()
    if apply:
        c.execute('SELECT id FROM accounts WHERE id=%s FOR UPDATE',(shop,)).fetchone()
    receipt = c.execute("""SELECT positions FROM dm_file_imports WHERE account_id=%s AND kind=%s AND digest=%s
                        AND effective_day=%s""",(shop,kind,digest,day)).fetchone()
    result = dict(kind=kind,title=TITLES[kind],day=day.isoformat(),duplicate=bool(receipt),applied=False)
    if receipt:
        return {**result,'positions':receipt['positions'],'detail':'Этот файл уже применён на эту дату.'}
    if kind=='price':
        updates,unknown = detmir_import.resolve(c,shop,kind,payload)
        if unknown:
            raise CostImportError(f'Не удалось сопоставить с каталогом строк: {len(unknown)}. Проверь: '
                                  + ', '.join(unknown[:10]))
        sample = next(iter(updates.values()))
        price,base,discount = sample
        label = ' / '.join(v for _,v in payload[0][0])
        detail = f'Первая позиция {label}. Цена со скидкой {price} ₽.'
        if base is not None:
            detail += f' Базовая цена {base} ₽.'
        if discount is not None:
            detail += f' Скидка {discount}%.'
        positions = len(updates)
        if apply:
            detmir_import.save(c,shop,kind,day,updates,[])
    elif kind=='profile':
        positions = detmir_profiles.process(c,shop,day,payload,apply)
        detail = 'Категории и указанные габариты будут использоваться для расчёта расходов FBO с выбранной даты.'
    elif kind=='tariffs':
        rates,storage,exceptions = payload
        positions = len(rates)
        detail = f'Тарифных категорий {positions}, условий хранения {len(storage)}, льготных периодов {len(exceptions)}.'
        if apply:
            detmir_tariffs.save(c,shop,day,payload)
    elif kind=='opening':
        saved = detmir_opening.apply(c,shop,day,payload,preview=not apply)
        positions = saved['items']
        detail = f"Остаток на конец дня, всего {saved['units']} шт."
    else:
        number,received,quantities = payload
        items = detmir_supplies.match(c,shop,quantities)
        positions = len(items)
        detail = f'УПД № {number}, всего {sum(quantities.values())} шт. Документ появится в разделе «Поставки · FBO».'
        if apply:
            c.execute("""INSERT INTO dm_shipment_documents(account_id,doc_number,doc_day,received_day,items)
                         VALUES(%s,%s,%s,%s,%s) ON CONFLICT(account_id,doc_day,doc_number) DO UPDATE SET
                         received_day=excluded.received_day,items=excluded.items""",(shop,number,day,received,Jsonb(items)))
    if apply:
        c.execute("""INSERT INTO dm_file_imports(account_id,kind,digest,effective_day,file_name,positions)
                     VALUES (%s,%s,%s,%s,%s,%s)""",(shop,kind,digest,day,Path(name).name[:255],positions))
    return {**result,'detail':detail,'positions':positions,'applied':apply}
