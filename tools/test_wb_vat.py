"""Два расчёта одной реализации WB, включая историю и выгрузку."""
import json
import subprocess
import tempfile
import unittest
from collections import defaultdict
from datetime import date
from pathlib import Path
from unittest.mock import patch

import stometric.web as web
from stometric import vat, tabcache, materialize
from stometric.tabs import basic
from stometric.sheets import pnl_real
from stometric.agg import real_week
from tools.test_audit_calculations import sale, tax, TaxDB
from tools.test_calendar import Standalone
from tools.test_monthly_reports import by_id


def setting(regime="УСН доход", **kw):
    return {**tax(regime, .06 if regime == "УСН доход" else .15, .22),
            "vat_mode":"both", "cost_vat":True, "purchase_vat_rate":.1, "vat_deduct_wb":.22, **kw}


class Vat(unittest.TestCase):
    def test_same_month_change_in_realization_and_opiu(self):
        from stometric.sheets import opiu_wb
        db = TaxDB([tax("УСН доход", .06), setting(valid_from=date(2026, 12, 14))])
        weeks = [dict(sale(1, 1220, day), cost=330, log_sales=122)
                 for day in ("2026-12-07", "2026-12-14")]
        with patch.object(real_week, "cached", return_value=weeks):
            report = by_id(basic.pnl_tax_compare(db, 1, dict(months=1)))
            opiu = opiu_wb.compute(db, 1, 2026)["rows"]
        expected = 73.2 + 60 + 220 - 30 - 22
        self.assertAlmostEqual(report[53]["total"], -expected)
        row = next(r for r in opiu if r["label"].strip() == "Налог")
        for key in ("2026-12", "year"):
            self.assertAlmostEqual(row[key], expected)

    def test_expense_base_and_returns(self):
        for regime, income in (("УСН доход", -60), ("УСН доходы-расходы", -90)):
                                                                                      
            a=defaultdict(float, retail_s=2440, retail_r=1220, forpay_s=2440, forpay_r=1220,
                          cost_s=660, cost_r=330, log_sales=122)
            r=pnl_real.calc(a, setting(regime))
            self.assertAlmostEqual(r[55],-220)
            self.assertAlmostEqual(r[56],52)
            self.assertAlmostEqual(r[54],income)
            self.assertAlmostEqual(r[57],600+income)
            for mode, output, credit in (("purchase",0,52),("sale",-220,0)):
                t=setting(regime,vat_mode=mode)
                if mode=="sale":
                    t.update(vat_deduct_wb=0,purchase_vat_rate=None)
                vat.validate(t)
                r=pnl_real.calc(a,t)
                self.assertAlmostEqual(r[55],output)
                self.assertAlmostEqual(r[56],credit)
            self.assertAlmostEqual(pnl_real.calc(a,setting(regime,cost_vat=False,purchase_vat_rate=None))[56],22)
            self.assertAlmostEqual(pnl_real.calc(a,setting(regime,vat_deduct_wb=0))[56],30)

    def test_special_rates_and_legacy(self):
        a=defaultdict(float,retail_s=1220,forpay_s=1098,cost_s=330)
        for reg in vat.USN:
            for rate in (0,.05,.07,.08):
                invalid=setting(reg,vat_rate=rate)
                self.assertEqual(pnl_real.calc(a,invalid)[56],0)
                with self.assertRaises(ValueError):
                    vat.validate(invalid)
                valid=dict(invalid,vat_mode="sale",vat_deduct_wb=0,purchase_vat_rate=None)
                vat.validate(valid)
                r=pnl_real.calc(a,valid)
                self.assertAlmostEqual(r[55],-1220*rate/(1+rate))
                self.assertEqual(r[56],0)
            self.assertEqual(pnl_real.calc(a,setting(reg,vat_mode=None))[56],0)
        old=dict(tax("ОСНО",.25,.22),cost_vat=True,vat_deduct_wb=.22)
        self.assertAlmostEqual(pnl_real.calc(a,old)[56],452*22/122)

    def test_scenario_rejects_forbidden_deductions_and_separates_cache(self):
        def read(**kw):
            t=setting(**kw)
            t.pop("valid_from")
            return web._comparison_options(3,json.dumps(t))
        for kw in [dict(vat_rate=.05),dict(vat_rate=.07),dict(regime="АУСН"),dict(vat_mode="sale"),
                   dict(vat_mode="other"),dict(purchase_vat_rate=-.1),dict(purchase_vat_rate=None),
                   dict(cost_vat=False),dict(purchase_vat_rate=.31)]:
            with self.assertRaises(web.HTTPException):
                read(**kw)
        keys={tabcache.fkey(tabcache.tab_params(None,'pnl_tax_compare',1,f)) for f in
              [read(),read(vat_mode="purchase"),read(purchase_vat_rate=.22),read(vat_deduct_wb=0)]}
        self.assertEqual(len(keys),4)

    def test_three_months_pairs_weighted_rates_and_line_items(self):
        data=[dict(sale(1,100,'2025-11-03'),cost=40),dict(sale(1,1220,'2026-01-05'),cost=330,log_sales=122,deliveries=2),
              dict(sale(1,2440,'2026-02-02'),cost=110,bonus_type='Джем',deduction=122,deliveries=4,qty=3)]
        db=TaxDB([tax("УСН доход",.06),setting(valid_from=date(2026,2,1))])
        scenario=setting('УСН доходы-расходы')
        with patch.object(real_week,"cached",return_value=data):
            simple=basic.pnl_tax_compare(db,1,dict(months=3))
            report=basic.pnl_tax_compare(db,1,dict(months=3,scenario=scenario))
            standalone=basic.pnl_tax_compare(TaxDB([scenario]),1,dict(months=3))
        periods=["total","2026-02","2026-01","2025-12"]
        self.assertEqual([x["field"] for x in simple["columns"]],["label",*periods])
        self.assertEqual([x["field"] for x in report["columns"]],["label",*[x for p in periods for x in (p,'alt_'+p)]])
        self.assertIn("2 из 3",report["columns"][1]["group"])
        for l,r,other in zip(simple["rows"][1:],report["rows"][5:],standalone["rows"][1:],strict=True):
            for p in periods:
                self.assertEqual(r.get(p),l.get(p))
                self.assertEqual(r.get("alt_"+p),other.get(p))
            self.assertIsNone(r.get("2025-12"))
            self.assertIsNone(r.get("alt_2025-12"))
        rows=by_id(report)
        self.assertEqual(rows[5]["total"],3660)
        self.assertAlmostEqual(rows[56]["total"],32)
        self.assertAlmostEqual(rows[56]["alt_total"],84)
        self.assertAlmostEqual(rows[8]["total"],122/4)
        self.assertAlmostEqual(rows[58]["total"],rows[57]["total"]/3660)
        self.assertAlmostEqual(rows[-57]["alt_total"],rows[57]["alt_total"]-rows[57]["total"])
        self.assertEqual(next(r for r in report["rows"] if r["label"]=="Джем")["alt_total"],122)

    def test_first_explicit_setting_does_not_apply_to_prior_month(self):
        first=setting(valid_from=date(2026,2,1))
        self.assertEqual(vat.at([first],date(2026,1,31)),vat.EMPTY)
        self.assertEqual(vat.at([first],"2026-02-01"),first)
        with patch.object(real_week,"cached",return_value=[sale(1,1220,"2026-01-05")]):
            rows=by_id(basic.pnl_tax_compare(TaxDB([first]),1,dict(months=1)))
            self.assertEqual(rows[53]["total"],0)


class Dashboard(unittest.TestCase):
    def setUp(self):
        from stometric.agg import buyout, nm_day
        from tools.test_dashboard_funnel_finance import fixture
        self.first, self.second = date(2026, 12, 1), date(2026, 12, 2)
        self.rows = [dict(fixture(), day=d, commission=15, returns_cost=-11) for d in (self.first, self.second)]
        self.enterContext(patch.object(nm_day, 'iter_cached', side_effect=lambda *a: iter(self.rows)))
        self.enterContext(patch.object(buyout, 'needed', return_value=True))
        self.enterContext(patch.object(buyout, 'for_nms', return_value=.8))

    def test_change_during_month_and_shared_profit(self):
        from stometric.sheets import dash5, by_days
        from stometric import rnp
        for regime in vat.USN:
            t = setting(regime, valid_from=self.second)
            c = TaxDB([tax("УСН доход", .06), t])
            windows = dict(before=(self.first, self.first), after=(self.second, self.second),
                           both=(self.first, self.second))
            for source in ("funnel", "statistics"):
                v = dash5.compute(c, 1, self.second, custom=windows, funnel_first=True, order_source=source)["values"]
                for n in (32, 33, 34, 35, 60, 61, 62, 63, 72, 73, 80, 81, 82, 83):
                    self.assertAlmostEqual(v["both"][n], v["before"][n] + v["after"][n], msg=str(n))
                self.assertEqual(v["before"][34], 0)
                self.assertAlmostEqual(v["after"][73], -1)
                if source == "funnel":
                    self.assertAlmostEqual(v["after"][33], -420*22/122)
                    self.assertAlmostEqual(v["after"][34], 160/11 + 221*22/122)
                else:
                    self.assertAlmostEqual(rnp.profit(self.rows[1], .8, rnp._rates(t)), v["after"][35])
            daily = by_id(by_days.compute(c, 1, self.first, self.second))[31]
            self.assertEqual(daily[str(self.first)], -4.5)
            net = vat.sale_tax(t, 75, -100, 40, 140)
            self.assertAlmostEqual(daily[str(self.second)], round(net, 2))
            self.assertAlmostEqual(daily["2026-12"], round(net - 4.5, 2))

    def test_special_rate_overrides_stale_card_vat(self):
        from stometric.sheets import dash5
        t = setting(vat_rate=.05, vat_mode="sale", purchase_vat_rate=None, vat_deduct_wb=0)
        self.rows[0].update(vat_orders=33, vat_deduct_orders=100, vat_deduct_buyouts=22)
        v = dash5.compute(TaxDB([t]), 1, self.first, custom={"d":(self.first, self.first)}, funnel_first=True)["values"]["d"]
        self.assertAlmostEqual(v[33], -20)
        self.assertEqual(v[34], 0)
        self.assertEqual(v[62], 0)
        self.assertAlmostEqual(v[32], -24)


class Postgres(unittest.TestCase):
    def test_migration_save_history_and_isolation(self):
        with tempfile.TemporaryDirectory(prefix="vat-wb-") as root:
            cluster=Path(root)/"db"
            subprocess.run(["/usr/lib/postgresql/16/bin/initdb","-D",str(cluster),"-A","trust","-U","test","--no-locale","--encoding=UTF8"],check=True,capture_output=True)
            c=Standalone(cluster,"vat_case")
            c.raw("""CREATE SCHEMA vat_case; SET search_path=vat_case;
              CREATE TABLE tax_settings(account_id int,valid_from date,regime text,rate numeric,vat_rate numeric,vat_deduct_wb numeric,cost_vat boolean,PRIMARY KEY(account_id,valid_from));
              INSERT INTO tax_settings VALUES (1,'2026-01-01','УСН доход',0.06,0.05,0,true);
              CREATE TABLE accounts(id int,name text,title text,marketplace text,workspace_id int);
              INSERT INTO accounts VALUES(1,'Test','Test','wb',5),(2,'Other','Other','ozon',5);
              CREATE TABLE service_news(title text,body text,tabs text[]);
              CREATE TABLE audit_log(user_id int,workspace_id int,action text,details jsonb);""")
            sql=(Path(__file__).resolve().parents[1]/"stometric/migrations/245_wb_vat_comparison.sql").read_text()
            c.raw(sql)
            c.raw(sql)
            self.assertEqual(c.execute("SELECT COUNT(*) n FROM service_news").fetchone()["n"],0)
            vf=date(2026,3,1)
            def save(shop=1, **kw):
                web.set_tax(shop,web.TaxIn(**setting(valid_from=vf,**kw)),{"id":91},c)
            with patch.object(web.auth,"shop_role",return_value="viewer"),self.assertRaises(web.HTTPException):
                save()
            with patch.object(web.auth,"shop_role",return_value="admin"), patch.object(materialize,"mark_cost_dirty") as dirty:
                for regime in vat.USN:
                    save(regime=regime)
                    form=basic.settings(c,1,{})
                    self.assertEqual(form["current"]["regime"],regime)
                    self.assertEqual(form["current"]["purchase_vat_rate"],.1)
                    self.assertEqual(form["current"]["vat_mode"],"both")
                    self.assertEqual(form["rows"][1]["vat_rate"],.05)
                    self.assertEqual(len(form["rows"]),2)
                with self.assertRaises(web.HTTPException):
                    save(vat_rate=.05)
                with self.assertRaises(web.HTTPException):
                    save(shop=2)
                self.assertEqual(dirty.call_count,2)
            self.assertEqual(c.execute("SELECT count(*) n FROM audit_log WHERE workspace_id=5").fetchone()["n"],2)
            self.assertIsNone(c.execute("SELECT vat_mode FROM tax_settings ORDER BY valid_from").fetchone()["vat_mode"])
