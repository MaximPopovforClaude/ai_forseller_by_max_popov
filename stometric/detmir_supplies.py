"""Товарные строки УПД. Цены документа не используются в расчёте заказов."""
from collections import defaultdict
from datetime import date
import re

from .cost_import import CostImportError
from .detmir_opening import normalized_code

MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
DOC = re.compile(r'сч[её]т[- ]фактура\s*№\s*([^\s]+)\s+от\s+(\d{1,2})\s+([а-я]+)\s+(\d{4})',re.I)


def _day(d,month,y):
    try:
        return date(int(y),MONTHS.index(month.lower())+1,int(d))
    except ValueError as exc:
        raise CostImportError('Проверь дату в УПД') from exc


def parse(rows):
    invoice = next((m for row in rows[:20] for v in row if isinstance(v,str) and (m:=DOC.search(v))),None)
    if not invoice:
        raise CostImportError('В УПД не удалось прочитать номер и дату счёта-фактуры')
    number,d,month,y = invoice.groups()
    day = _day(d,month,y)
    received = None
    cols = None
    items = defaultdict(int)
    ended = False
    for row in rows:
        cells = [str(v).strip() if v is not None else '' for v in row]
        if not cols:
            if all(key in cells for key in ('А','1','1а','2','2а','3')):
                cols = [cells.index(key) for key in ('А','1','2','2а','3')]
            continue
        if any('всего к оплате' in v.lower() for v in cells):
            ended = True
        if ended:
            for i,v in enumerate(cells):
                if 'дата получения (приемки)' in v.lower().replace('ё','е'):
                    digits = ' '.join(filter(None,cells[i+1:])).replace('«','').replace('»','')
                    stamp = re.search(r'(\d{1,2})\s+([А-Яа-я]+)\s+(\d{2})\s*(\d{2})',digits)
                    if stamp:
                        d,m,yy,yy2 = stamp.groups()
                        received = _day(d,m,yy+yy2)
            continue
        if not any(cells):
            continue
        if max(cols) >= len(cells):
            raise CostImportError('Неполная товарная строка УПД')
        code,seq,unit,symbol,qty = (cells[i] for i in cols)
        if not seq.isdecimal() or not code or (unit != '796' and symbol.lower() not in ('шт','шт.')):
            raise CostImportError('Проверь код товара и единицу «шт.» в товарной строке УПД')
        if not qty.isascii() or not qty.isdigit() or not 0 < int(qty) < 10**9:
            raise CostImportError(f'Проверь количество в строке {seq} УПД')
        items[normalized_code(code)] += int(qty)
    if not ended or not items:
        raise CostImportError('В УПД не найдена полная таблица товаров')
    return day,(number,received,items)


def match(c,shop,items):
    products = c.execute("""SELECT DISTINCT ON (product_id,variant) product_id,variant,product_code,article,title
        FROM dm_catalog_prices WHERE account_id=%s ORDER BY product_id,variant,day DESC""",(shop,)).fetchall()
    lookup = defaultdict(list)
    for p in products:
        lookup[normalized_code(p['product_code'])].append(p)
    result = []
    for code,qty in items.items():
        matches = lookup[code]
        if len(matches) != 1:
            raise CostImportError(f'Код ДМ {code} не удалось однозначно сопоставить с товаром этого магазина')
        result.append({**matches[0],'qty':qty})
    return result
