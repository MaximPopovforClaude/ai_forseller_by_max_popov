"""Дневной XLSX, пересекающийся период и автоматическая догрузка на отдельной PostgreSQL."""
import io
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

import openpyxl
import stometric.web
from stometric import entry, entry_coverage
from tools.test_calendar import Standalone

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 12, 9)
NEXT = date(2026, 12, 10)


def workbook(start, end, rows, header=None):
    wb = openpyxl.Workbook()
    info = wb.active
    info.title = "Общая информация"
    if start:
        info.append(["Выбранный период", f"С {start} по {end}"])
    ws = wb.create_sheet("Детализация по артикулам")
    ws.append(header or ["Раздел", "Точка входа", "Артикул ВБ", "Показы", "Переходы в карточку", "Добавления в корзину", "Заказы"])
    for sku, views in rows:
        ws.append(["Поиск", "Выдача", sku, views, 2, 1, 0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class Fixture(Standalone):
    @contextmanager
    def cursor(self):
        yield self

    def executemany(self, query, rows):
        for row in rows:
            self.execute(query, row)


class ReplacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.cluster = Path(cls.tmp.name) / "db"
        subprocess.run(["/usr/lib/postgresql/16/bin/initdb", "-D", str(cls.cluster), "-A", "trust",
                        "--no-locale", "--encoding=UTF8"], capture_output=True, check=True)

    def test_exact_period_and_finalized_autoload(self):
        c = Fixture(self.cluster, "public")
        c.raw("CREATE TABLE accounts(id int primary key); CREATE TABLE users(id int primary key);"
              "INSERT INTO accounts VALUES (1),(2); INSERT INTO users VALUES (7);"
              "CREATE TABLE nomenclature(account_id int, nm_id bigint);"
              "INSERT INTO nomenclature VALUES (1,111),(1,222),(2,333);"
              + (ROOT / "stometric/migrations/049_entry_points.sql").read_text())

        def save(start, end, rows, shop=1, **kw):
            return entry.save(c, shop, 7, workbook(start, end, rows), "report.xlsx", **kw)

        def data():
            return c.execute("""SELECT account_id,d_from,d_to,nm_id,views FROM entry_reports r JOIN entry_rows
                                ON r.id=report_id ORDER BY account_id,d_from,d_to,nm_id""").fetchall()

        with patch.object(entry, "refresh_alerts"), patch.object(entry, "notify_fresh"):
            original = save(DAY, DAY, [(111, 10), (222, 20)])
            save(NEXT, NEXT, [(111, 30)])
            save(DAY, NEXT, [(111, 40)])
            save(DAY, DAY, [(333, 50)], shop=2)
            before = data()
            with self.assertRaises(entry.EntryError):
                save(DAY, NEXT, [(111, 100)], expected_day=DAY)
            with self.assertRaises(entry.EntryError):
                save(NEXT, NEXT, [(111, 100)], expected_day=DAY)
            with self.assertRaises(entry.EntryError):
                save(DAY, DAY, [(333, 100)], expected_day=DAY)
            with self.assertRaises(entry.EntryError):
                save(DAY, DAY, [], expected_day=DAY)
            self.assertEqual(data(), before)
            result = save(DAY, DAY, [(222, 33), (222, 11)], expected_day=DAY)
            self.assertEqual((result["id"], result["replaced"], result["rows"]), (original["id"], True, 1))
            self.assertEqual(data(), [{**before[1], "views": 44}] + before[2:])
            c.raw(f"UPDATE entry_reports SET uploaded_at='2026-12-09 20:59:59+00' WHERE id={original['id']};")
            self.assertFalse(entry_coverage.daily_days(c, [1], DAY, DAY, finalized_only=True))
            result = save(DAY, DAY, [(111, 55)], expected_day=DAY, only_missing=True)
            self.assertTrue(result["replaced"])
            c.raw(f"UPDATE entry_reports SET uploaded_at='2026-12-09 21:00:00+00' WHERE id={original['id']};")
            self.assertIn(1, entry_coverage.daily_days(c, [1], DAY, DAY, finalized_only=True))
            result = save(DAY, DAY, [(111, 99)], expected_day=DAY, only_missing=True)
            self.assertTrue(result["skipped"])
            self.assertEqual(data()[0]["views"], 55)

    def test_filename_cannot_override_missing_workbook_date(self):
        with self.assertRaises(entry.EntryError):
            entry.parse(workbook(None, None, [(111, 10)]), "09.12.2026-09.12.2026.xlsx", expected_day=DAY)

    def test_period_only_is_never_displayed_as_day_or_week(self):
        period = [{"id": 3, "d_from": DAY, "d_to": NEXT}]
        for mode in ("days", "weeks"):
            self.assertEqual(entry._periods(period, mode, None), [])
        self.assertEqual(entry._periods(period, "reports", None)[0]["n_days"], 2)

    def test_december_header_and_safe_replace(self):
        import zipfile
        day = date(2026, 12, 23)
        names = [" Раздел ", "Точка\nвхода", "Артикул\u00a0WB", "Показы, шт.", "Переходы в карточку, раз",
                 "Добавления в корзину (шт.)", "ЗАКАЗЫ", "Артикул продавца", "Заказы, ₽"]
        def upload(labels, sku=111):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as archive:
                archive.writestr("wb.xlsx", workbook(day, day, [(sku, 83)], labels))
            return entry.save(c, 1, 7, buf.getvalue(), "report.zip", expected_day=day)
        c = Fixture(self.cluster, "december")
        c.raw("CREATE SCHEMA december;")
        c.raw("CREATE TABLE accounts(id int primary key); CREATE TABLE users(id int primary key);"
              "INSERT INTO accounts VALUES (1); INSERT INTO users VALUES (7);"
              "CREATE TABLE nomenclature(account_id int, nm_id bigint); INSERT INTO nomenclature VALUES (1,111);"
              + (ROOT / "stometric/migrations/049_entry_points.sql").read_text())
        with patch.object(entry, "refresh_alerts"), patch.object(entry, "notify_fresh"):
            self.assertEqual(upload(names)["rows"], 1)
            for bad in [names + ["Артикул ВБ"], names[:2]+["Артикул продавца"]+names[3:],
                        names[:6]+["Заказы, %"]+names[7:]]:
                with self.assertRaises(entry.EntryError):
                    upload(bad)
            with self.assertRaises(entry.EntryError):
                upload(names, 333)
            row = c.execute("SELECT account_id,d_from,d_to,nm_id,views,clicks,carts,orders FROM entry_reports r JOIN entry_rows ON r.id=report_id").fetchone()
            self.assertEqual(row, dict(account_id=1,d_from=str(day),d_to=str(day),nm_id=111,views=83,clicks=2,carts=1,orders=0))
