"""Cross-check daily profit against known orders, buyouts, fees, tax and dated cost."""
from datetime import timedelta
import unittest
from unittest.mock import patch

from tools.test_audit_ozon_order_prices import DAY, DB, Rows, posting
from stometric.sheets import ozdash, ymdash


class EconomicsDB(DB):
    cost_day = DAY
    price_fees = {"sales_percent_fbo": 10, "fbo_direct_flow_trans_min_amount": 4,
                  "fbo_direct_flow_trans_max_amount": 8, "fbo_deliv_to_customer_amount": 4}

    def execute(self, sql, params=()):
        if "FROM cost_price" in sql:
            return Rows([dict(nm_id=1, valid_from=self.cost_day, cost=20)])
        if "FROM oz_products" in sql:
            return Rows([dict(sku=1, com=[], price_fees=self.price_fees)])
        if "FROM tax_settings" in sql:
            return Rows([dict(regime="УСН доход", rate=6)])
        return super().execute(sql, params)


class OrderProfit(unittest.TestCase):
    def test_ozon(self):
        old = DAY - timedelta(days=25)
        c = EconomicsDB([posting(qty=2, price="100"), posting(day=old, qty=3),
                         posting(day=old, qty=1, status="cancelled"),
                         posting(day=old, qty=1, status="delivering")])
        def result():
            report = ozdash.compute(c, 1, DAY, DAY)
            return next(row["d0"] for row in report["rows"] if row["key"]=="o_profit")
        self.assertEqual(result(), 81)                                                                      
        c.rows.append(posting(sku=2,qty=1))
        self.assertIsNone(result())
        gap=ozdash.compute(c,1,DAY,DAY)["order_profit_gaps"][str(DAY)]
        self.assertEqual((gap["value"],gap["known"],gap["total"]),(81,2,3))
        self.assertIn("себестоимость на дату заказа",gap["reasons"])
        c.rows.pop()
        c.cost_day = DAY + timedelta(days=1)
        self.assertIsNone(result())
        c.cost_day = DAY
        c.price_fees = {"sales_percent_fbo": 10}
        self.assertIsNone(result())
        c.rows = c.rows[1:]
        self.assertIsNone(result())                                                 

    def test_yandex(self):
        old = DAY - timedelta(days=25)
        def item(day, status, qty, charge=0):
            return dict(order_id=qty, order_day=day, sku=1, status=status, unit=100, qty=qty,
                        initial_qty=qty, total=100*qty, w=1, comm={"FEE":charge}, buyer=100*qty,
                        cashback=0, coupons=0, offer_id="a")
        rows = [item(DAY,"PROCESSING",2), item(old,"DELIVERED",3,30), item(old,"CANCELLED_IN_DELIVERY",1)]
        def items(c, shop, start, end, by):
            return [r for r in rows if start <= r["order_day"] <= end] if by=="order_day" else []
        c = EconomicsDB([])
        with patch.object(ymdash, "items", items):
            def result():
                return ymdash.compute(c,1,DAY,DAY)["V"][DAY]["o_profit"]
            self.assertEqual(result(), 96)                                                              
            rows.append(dict(item(DAY,"PROCESSING",1),sku=2))
            self.assertIsNone(result())
            gap=ymdash.compute(c,1,DAY,DAY)["order_profit_gaps"][str(DAY)]
            self.assertEqual((gap["value"],gap["known"],gap["total"]),(96,2,3))
            rows.pop()
            c.cost_day = DAY + timedelta(days=1)
            self.assertIsNone(result())
            c.cost_day = DAY
            rows[1]["comm"] = {}
            self.assertIsNone(result())
