"""WB profit coverage in the dashboard, per-article view and downloads."""
import stometric.web
from datetime import date, timedelta
from io import BytesIO
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from stometric import export
from stometric.agg import buyout, nm_day
from stometric.sheets import funnel_orders as fo
from stometric.tabs import basic
from tools.test_audit_calculations import TaxDB, tax
from tools.test_dashboard_funnel_finance import fixture

DAY = date(2026, 12, 14)


class DashboardProfit(unittest.TestCase):
    def setUp(self):
        self.rows = [{**fixture(), 'day': DAY - timedelta(days=i)} for i in range(75)]
        self.gap = {**fixture(), 'nm_id': 102, 'f_orders': 3, 'cost_orders': None, 'ads_upd': 1000}
        self.rows += [{**self.gap, 'day': DAY - timedelta(days=i)} for i in range(12)]
        self.costs = {}
        self.regime = tax('Другая СНО')
        for target, name, args in (
            (nm_day, 'iter_cached', dict(side_effect=lambda *a: iter(sorted(self.rows, key=lambda x: x['day'])))),
            (buyout, 'needed', dict(return_value=True)),
            (buyout, 'for_nms', dict(return_value=.8)),
            (basic, 'today_msk', dict(return_value=DAY + timedelta(days=1))),
            (basic, 'group_nms', dict(return_value=[101, 102])),
            (fo, 'cost_history', dict(return_value=self.costs)),
        ):
            p = patch.object(target, name, **args)
            p.start()
            self.addCleanup(p.stop)

    def report(self, name='dash5', source='funnel'):
        f = dict(date_to=DAY, group='group', nm_ids=[101, 102], order_source=source)
        return getattr(basic, name)(TaxDB([self.regime]), 1, f)

    def index(self, *args, **kwargs):
        return {r['row']: r for r in self.report(*args, **kwargs)['rows']}

    def test_partial_day_week_month_and_forecast(self):
        data = self.index()
        self.assertIsNone(data[35]['C'])
        self.assertIsNone(data[36]['C'])
        self.assertIsNone(data[35]['E'])
        self.assertIsNone(data[36]['N'])
        self.assertEqual(data[35]['J'], 179 * 30)
        for n in (35, 36):
            details = data[n]['order_profit_details']
            self.assertEqual(set(details), set('CDFGIM'))
            for col, days, incomplete in [('C', 1, 1), ('D', 1, 1), ('F', 7, 7), ('G', 7, 4),
                                           ('I', 14, 12), ('M', 15, 12)]:
                d = details[col]
                self.assertEqual((d['known'], d['total']), (5 * days, 5 * days + 3 * incomplete))
                self.assertEqual(d['value'], 179 * (31 if col == 'M' else days))
                self.assertEqual(d['pct'], round(179 / 560, 4))
                self.assertIn('себестоимость', d['reasons'][0]['label'])
                self.assertEqual(d['examples'][0]['nm_id'], 102)
            self.assertEqual(details['C']['examples'][0]['day'], str(DAY))

    def test_item_group_recovery_and_no_fallback_to_statistics(self):
        for view in ('dash_nm', 'dash_group', 'dash_nm_days'):
            col = 'd0' if view == 'dash_nm_days' else 'C'
            self.assertEqual(self.index(view)[35]['order_profit_details'][col]['value'], 179)
            self.assertNotIn('order_profit_details', self.index(view, 'statistics')[35])
        self.costs[102] = [(DAY, 40)]
        data = self.index()
        self.assertIsNotNone(data[35]['C'])
        self.assertNotIn('C', data[35]['order_profit_details'])
        self.assertIn('D', data[35]['order_profit_details'])

    def test_unknown_funnel_and_no_known_orders(self):
        self.rows = [{**self.gap, 'day': DAY}]
        d = self.index()[35]['order_profit_details']['C']
        self.assertEqual(d['known'], 0)
        self.assertIsNone(d['value'])
        self.rows.append({**fixture(), 'day': DAY, 'f_orders': None, 'f_orders_sum': None})
        d = self.index()[35]['order_profit_details']['C']
        self.assertIsNone(d['total'])
        self.assertIsNone(d['value'])
        self.assertIn('отчёт', d['reasons'][0]['label'])

    def test_percentage_uses_same_base_after_tax_and_includes_overhead(self):
        self.regime = tax('УСН доход', .06)
        self.rows.append({**fixture(), 'nm_id': 103, 'day': DAY, 'f_orders': 0, 'f_orders_sum': 0,
                          'ads_upd': 300})
        self.rows[1]['f_orders_sum'] = 1050
        partial = self.index()[35]['order_profit_details']
        self.assertEqual(partial['C']['value'], round(179 - 315 - .06 * 525 * .8, 2))
        self.rows = [r for r in self.rows if r['nm_id'] != 102]
        full = self.index()
        for col, info in partial.items():
            self.assertEqual(info['value'], full[35][col])
            self.assertEqual(info['pct'], full[36][col])

    def test_distinct_reasons_do_not_drop_known_period_expenses(self):
        missing_commission = {**fixture(), 'day': DAY, 'nm_id': 3_000_000_012, 'commission_offer_orders': None}
        missing_delivery = {**fixture(), 'day': DAY, 'nm_id': 104, 'logistics_avg_orders': None, 'logistics_orders': None}
        self.rows.extend([missing_delivery, missing_commission])
        report = self.report()
        self.assertIn("учтено 5 из 18", report['note'])
        day = next(row for row in report['rows'] if row['row'] == 35)['order_profit_details']['C']
        self.assertEqual({x['nm_id'] for x in day['examples']}, {102, 104, 3_000_000_012})
        self.assertEqual(day['value'], 179)
        self.assertEqual({x['label'] for x in day['reasons']}, {
            'себестоимость на дату заказа', 'стоимость логистики', 'комиссия WB'})

    def test_no_percentage_when_covered_buyer_revenue_is_zero(self):
        with patch.object(buyout, 'for_nms', return_value=0):
            info = self.index()[36]['order_profit_details']['C']
            self.assertEqual(info['value'], -165)
            self.assertIsNone(info['pct'])

    def test_export_labels_partial_amounts_separately(self):
        wb = load_workbook(BytesIO(export.build(self.report(), fields=['label', 'C', 'J'])))
        rows = list(wb.active.values)
        cash = next(r for r in rows if str(r[0]).startswith('Частичная прибыль') and '₽' in r[0])
        self.assertEqual(cash[1:], (179, None))
        self.assertTrue(any(r[1] == '5 из 8' for r in rows))
        self.assertTrue(any('себестоимость' in str(r[1]) for r in rows))
        selected = load_workbook(BytesIO(export.build(self.report(), fields=['C'])))
        self.assertEqual(selected.active['A1'].value, 'Показатели')
        self.assertTrue(any(r[1] == round(179 / 560, 4) and 'Частичная' in r[0]
                            for r in selected.active.values))
