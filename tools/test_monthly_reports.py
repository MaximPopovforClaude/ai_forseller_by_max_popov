"""Calendar and scenario comparisons against the existing day and realization dashboards."""
import io
import json
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import stometric.web as web
from openpyxl import load_workbook
from stometric import api_total, gdrive, tabcache
from stometric.agg import buyout, nm_day, real_week
from stometric.sheets import pnl_real
from stometric.tabs import basic
from tools.test_audit_calculations import TaxDB, tax, sale
from tools.test_dashboard_funnel_finance import fixture


def by_id(report):
    return {r['row']: r for r in report['rows'] if r['fmt'] != 'h'}


class Monthly(unittest.TestCase):
    def setUp(self):
        self.db = TaxDB([tax('УСН доход', .06)])
        self.days = [date(2025,12,31), date(2026,1,1), date(2026,1,2)]
        self.rows = [dict(fixture(), day=day, f_orders_sum=700+i*100) for i,day in enumerate(self.days)]
        self.f = dict(date_from=self.days[0], date_to=self.days[-1], nm_ids=[101])
        self.enterContext(patch.object(nm_day, 'iter_cached', side_effect=lambda *a: iter(self.rows)))
        self.enterContext(patch.object(buyout, 'needed', return_value=True))
        self.enterContext(patch.object(buyout, 'for_nms', return_value=.8))
        self.enterContext(patch.object(basic, 'today_msk', return_value=date(2026,1,3)))

    def test_calendar_equals_every_month_subtotal_in_either_mode(self):
        for mode in ('funnel', 'statistics'):
            f = {**self.f, 'order_source': mode}
            daily = basic.by_days(self.db, 1, f)
            months = basic.by_months(self.db, 1, f)
            self.assertEqual([x['field'] for x in months['columns']], ['label','2026-01','2025-12'])
            self.assertEqual(months['rows'], [{k:v for k,v in row.items() if k not in map(str,self.days)}
                                               for row in daily['rows']])
            self.assertEqual(by_id(months)[12]['2026-01'],1700)

    def test_sku_calendar_matches_day_and_recomputes_rates(self):
        for mode in ('funnel', 'statistics'):
            f = {**self.f, 'order_source': mode, 'date_to': date(2026,1,3)}
            days = by_id(basic.dash_nm_days(self.db,1,f))
            months = by_id(basic.dash_nm_months(self.db,1,f))
            self.assertEqual(months.keys(),days.keys())
            for n in months:
                self.assertEqual(months[n]['2025-12'],days[n]['d2'])
            self.assertEqual(months[10]['2026-01'],170 if mode=='funnel' else 100)
            self.assertEqual(months[35]['2026-01'],round(days[35]['d0']+days[35]['d1'],2))
        self.assertIn('msg',basic.dash_nm_months(self.db,1,dict(self.f,nm_ids=None))['rows'][0])

    def test_empty_month_is_not_a_zero(self):
        for mode in ('funnel', 'statistics'):
            for fn in (basic.by_months, basic.dash_nm_months):
                report = fn(self.db, 1, {**self.f, 'date_from': date(2025,11,1), 'order_source': mode})
                self.assertTrue(all(row.get('2025-11') is None for row in report['rows']))

    def test_wb_total_breakdown_only_counts_covered_orders(self):
        self.rows.append(dict(self.rows[-1], nm_id=102, f_orders_sum=5000, cost_orders=None, ads_upd=200))
        with patch.object(api_total, '_cached', side_effect=lambda c,k,s,f: basic.by_days(c,s,f)):
            series,_ = api_total._wb(self.db,1,self.f)
        last=series['2026-01-02']
        self.assertEqual(last['orders'],5900)
        self.assertEqual(last['order_gap']['known'],5)
        self.assertNotIn('examples',last['order_gap'])
        for day in series.values():
            b=day['order_breakdown']
            self.assertEqual(b['ads'],-100)
            self.assertEqual(b['qty'],5)
            self.assertAlmostEqual(b['expected'],b['gross']*.8)
            self.assertAlmostEqual(day['order_profit'],sum(b[k] for k in ('expected','ads','other','logistics','commission','tax'))-b['cost'])
        self.assertEqual(last['order_breakdown']['gross'],900)


class Comparison(unittest.TestCase):
    def setUp(self):
        self.db=TaxDB([tax('УСН доход',.06), tax('УСН доход',.10,start=date(2026,12,14))])
        self.groups=[sale(101,3_000_000,'2026-01-05'), sale(101,1000,'2026-12-07'), sale(101,2000,'2026-12-14')]
        self.cached=self.enterContext(patch.object(real_week,'cached',return_value=self.groups))
        self.scenario=json.dumps(dict(regime='УСН доход',rate=.05))

    def test_real_history_scenario_gaps_and_totals(self):
        start=list(self.db.history)
        f=web._comparison_options(12,self.scenario)
        report=basic.pnl_tax_compare(self.db,1,f)
        self.cached.assert_called_once()
        self.assertEqual(self.db.history,start)
        self.assertEqual(len(report['columns']),27)
        self.assertTrue(all(r.get('2026-11') is None for r in report['rows']))
        profits=[by_id(report)[57][f] for f in ('2026-12','alt_2026-12')]
        self.assertEqual(profits,[2740,2850])
        self.assertEqual(by_id(report)[-57]['alt_2026-12'],110)
        baseline=by_id(basic.pnl_real_month(self.db,1,{}))
        for n in baseline:
            if n is not None:
                self.assertEqual(next(r for r in report['rows'] if r['row']==n)['2026-12'],baseline[n]['2026-12'])
        self.assertEqual(len(basic.pnl_tax_compare(self.db,1,{'months':1})['columns']),3)

    def test_ndfl_keeps_ytd_and_same_ad_source(self):
        scenario=tax(pnl_real.IP)
        with patch.object(pnl_real,'ads_fact',return_value={'2026-12-07':100.0}) as ads:
            combined=pnl_real.compute(self.db,1,1,monthly=True,comparison=True,scenario=scenario,ads_mode='fact')
            ads.assert_called_once()
            single=pnl_real.compute(TaxDB([scenario]),1,12,monthly=True,ads_mode='fact')
        self.assertEqual(combined['periods'],['2026-12'])
        for n in [51,53,54,55,56,57]:
            self.assertEqual(by_id(combined['scenario'])[n]['2026-12'],by_id(single)[n]['2026-12'])
        self.assertEqual(by_id(combined)[51],by_id(combined['scenario'])[51])

    def test_validation_and_cache(self):
        for count, encoded in [(0,None),(13,None),(1,'{}'),(1,'null'),(1,'{"regime":"ОСНО","rate":-1}'),
                               (1,'{"regime":"ZZ","rate":0.2}'),(1,'{"regime":"ОСНО","rate":0.2,"user_id":4}')]:
            with self.assertRaises(web.HTTPException):
                web._comparison_options(count,encoded)
        key=lambda n,s: tabcache.tab_params(self.db,'pnl_tax_compare',1,web._comparison_options(n,s))
        self.assertNotEqual(key(1,None),key(2,None))
        self.assertNotEqual(key(1,None),key(1,self.scenario))

    def test_excel_and_google(self):
        db=MagicMock()
        db.execute.return_value.fetchone.return_value={'t':'Synthetic','workspace_id':1}
        args=dict(u={'id':99,'email':'test@example.invalid'},c=db,pnl_months=1,pnl_scenario=self.scenario)
        with patch.object(web.auth,'shop_role',return_value='viewer'),patch('stometric.exclusions.excluded',return_value=[]), \
             patch.object(web,'_cached',side_effect=lambda c,k,s,f:getattr(basic,k)(self.db,s,f)), \
             patch.object(gdrive,'ready',return_value=True),patch.object(gdrive,'upload',return_value={'url':'https://example.invalid/test'}) as upload,patch.object(web,'_audit'):
            response=web.tab_xlsx(1,'pnl_tax_compare',**args)
            values=lambda b:list(load_workbook(io.BytesIO(b),data_only=True).active.values)
            excel=values(response.body)
            self.assertTrue(any(r[0]=='Изменение прибыли после налога, ₽' and r[2]==r[4]==110 for r in excel))
            web.tab_gsheet(1,'pnl_tax_compare',**args)
            self.assertEqual(values(upload.call_args.args[1]),excel)
            self.groups[1]["cost"]=330
            self.groups[2]["cost"]=660
            for regime in ("УСН доход", "УСН доходы-расходы"):
                args.update(pnl_months=3,pnl_scenario=json.dumps(dict(regime=regime,rate=.1,vat_rate=.22,
                            vat_mode="both",vat_deduct_wb=.22,cost_vat=True,purchase_vat_rate=.1)))
                paired=values(web.tab_xlsx(1,'pnl_tax_compare',**args).body)
                self.assertTrue(any(r[1:5]==("Текущая СНО","Альтернативная СНО")*2 for r in paired))
                self.assertTrue(any(r[0]=="НДС к вычету" and r[1:]==(0,90,0,90,None,None,None,None) for r in paired))
                web.tab_gsheet(1,'pnl_tax_compare',**args)
                self.assertEqual(values(upload.call_args.args[1]),paired)
