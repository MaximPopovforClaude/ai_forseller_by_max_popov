"""Именованный начальный остаток FBO из XLSX. Снимки маркетплейса хранятся отдельно."""
from collections import defaultdict
from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo
from zipfile import ZipFile

from .cost_import import CostImportError, open_xlsx

HEADERS = ('Дата остатка', 'ID ДМ', 'Код ДМ', 'Артикул продавца', 'Остаток FBO, шт.')


def normalized_code(value):
    code = str(value or '').strip()
    return (code.lstrip('0') or '0') if code.isdecimal() else code


def parse(raw):
    try:
        with ZipFile(BytesIO(raw)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 30_000_000:
                raise CostImportError('Распакованный файл больше 30 МБ')
        book = open_xlsx(BytesIO(raw))
        try:
            sheet = book['Начальный остаток']
            values = sheet.iter_rows(values_only=True)
            header = next(values, ())
            columns = [header.index(name) for name in HEADERS]
            return _read_rows(values, columns)
        finally:
            book.close()
    except CostImportError:
        raise
    except Exception as exc:
        raise CostImportError('Нужен файл XLSX с листом «Начальный остаток» и столбцами ' + ', '.join(HEADERS)) from exc


def _read_rows(rows, columns):
    today = datetime.now(ZoneInfo('Europe/Moscow')).date()
    day = None
    lines = []
    for n, row in enumerate(rows, 2):
        if not any(value is not None for value in row):
            continue
        if n > 20_001 or max(columns) >= len(row):
            raise CostImportError(f'Проверь строку {n}. Файл может содержать до 20 000 позиций')
        stamp, pid, code, article, qty = (row[i] for i in columns)
        if isinstance(stamp, datetime):
            stamp = stamp.date()
        if not isinstance(stamp, date) or stamp > today or (day and day != stamp):
            raise CostImportError(f'В строке {n} нужна дата Excel. Все остатки должны относиться к одному прошедшему или текущему дню')
        day = stamp
        if not str(pid).isascii() or not str(pid).isdecimal() or not 0 < int(pid) < 2**63:
            raise CostImportError(f'Проверь ID ДМ в строке {n}')
        if not str(qty).isascii() or not str(qty).isdecimal() or int(qty) >= 2**63:
            raise CostImportError(f'В строке {n} нужно целое неотрицательное количество')
        article = str(article or '').strip()
        if not article:
            raise CostImportError(f'Нет артикула продавца в строке {n}')
        lines.append((int(pid), str(code or '').strip(), article, int(qty)))
    if not lines:
        raise CostImportError('В файле нет начальных остатков')
    return day, lines


def apply(c, shop, day, lines, *, preview=False):
    products = c.execute("""SELECT DISTINCT ON (product_id,variant) product_id,variant,product_code,article
        FROM dm_catalog_prices WHERE account_id=%s AND product_id=ANY(%s)
        ORDER BY product_id,variant,day DESC""", (shop, sorted({r[0] for r in lines}))).fetchall()
    by_id = defaultdict(list)
    for product in products:
        by_id[product['product_id']].append(product)
    updates = {}
    for pid, code, article, qty in lines:
        matches = [p for p in by_id[pid]
                   if (not p['article'] or p['article'] == article)
                   and (not code or not p['product_code'] or normalized_code(p['product_code']) == normalized_code(code))]
        if len(matches) != 1:
            raise CostImportError(f'Не удалось однозначно определить товар и размер в каталоге магазина для {article} (ID {pid})')
        key = pid, matches[0]['variant']
        if key in updates:
            raise CostImportError(f'Товар {article} встречается дважды. Оставь одну строку с итоговым количеством')
        updates[key] = article, qty
    result = {'day':day.isoformat(), 'items':len(lines), 'units':sum(r[3] for r in lines)}
    if preview:
        return result
    for (pid, variant), (article, qty) in sorted(updates.items()):
        c.execute("""INSERT INTO dm_opening_stock(account_id,day,product_id,variant,article,qty)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(account_id,day,product_id,variant)
            DO UPDATE SET qty=excluded.qty, article=excluded.article
            WHERE (dm_opening_stock.qty,dm_opening_stock.article) IS DISTINCT FROM (excluded.qty,excluded.article)""",
                  (shop, day, pid, variant, article, qty))
    return result
