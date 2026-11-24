"""Exercise the planning API against migrated synthetic rows, including promotion and the previous schema."""
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack

import stometric.web
from fastapi import HTTPException
from stometric import api_manager as api, planning
from tools.test_calendar import Standalone


class PlanDb(Standalone):
    def execute(self, query, args=()):
        cur = super().execute(query,args)
        for row in cur:
            for key in ('month','base_month'):
                if isinstance(row.get(key),str):
                    row[key] = date.fromisoformat(row[key])
        return cur


class VersionTests(unittest.TestCase):
    def test_create_edit_activate_and_restore(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as ctx:
            cluster = Path(temp)/'pg'
            subprocess.run(['/usr/lib/postgresql/16/bin/initdb','-D',cluster,'-A','trust','--no-locale','--encoding=UTF8'],
                           check=True,capture_output=True)
            c=PlanDb(cluster,'sample')
            sql=Path('stometric/migrations')
            c.raw('CREATE SCHEMA sample; SET search_path=sample; CREATE TABLE accounts(id int PRIMARY KEY);'
                  'CREATE TABLE users(id int PRIMARY KEY); INSERT INTO accounts VALUES (1),(2); INSERT INTO users VALUES(5);'
                  'CREATE TABLE shop_settings(account_id int,key text,value jsonb,updated_at timestamptz DEFAULT now(), PRIMARY KEY(account_id,key));'
                  +(sql/'016_planning.sql').read_text()+(sql/'017_plan_method.sql').read_text()+(sql/'025_plan_cash.sql').read_text())
            c.raw("INSERT INTO plan_items(account_id,nm_id,main_query) VALUES(1,44,'чашка')")
            c.raw((sql/'178_plan_versions.sql').read_text())
            c.raw((sql/'178_plan_versions.sql').read_text())
            ctx.enter_context(patch.object(api,'_role',return_value={'workspace_id':1}))
            ctx.enter_context(patch.object(api,'_audit'))
            ctx.enter_context(patch.object(planning,'base_month',return_value=date(2026,10,1)))
            for name, value in [('_facts',{44:{'qty':12,'price':100,'ads_share':0}}),('_unit_params',{}),
                                ('_own_monthly',{}),('_manual_ref',{}),('_season',{}),('_tax',('Иная',0))]:
                ctx.enter_context(patch.object(planning,name,return_value=value))
            user={'id':5}
            one=api.plan_draft(1,api.PlanDraftIn(title='Август',base_month=date(2026,8,1)),user,c)['id']
            two=api.plan_draft(1,api.PlanDraftIn(title='Сентябрь',base_month=date(2026,9,1)),user,c)['id']
            self.assertEqual(planning.table(c,1,one)['months'][0],'2026-11-01')
            self.assertEqual(planning.table(c,1,two)['base_month'],'2026-09-01')
            cell=api.PlanCellIn(nm_id=44,month=date(2026,11,1),field='qty',value=30)
            api.plan_cell(1,cell,one,user,c)
            self.assertEqual(planning.table(c,1,one)['total']['2026-11-01']['qty'],30)
            self.assertEqual(planning.table(c,1,two)['total']['2026-11-01']['qty'],12)
            self.assertEqual(planning.active_id(c,1),0)
            api.plan_activate(1,one,user,c)
            self.assertEqual(planning.table(c,1)['total']['2026-11-01']['qty'],30)
            self.assertEqual(len(planning.versions(c,1)),3)
            with self.assertRaises(HTTPException):
                api.plan_activate(2,one,user,c)
            api.plan_activate(1,0,user,c)
            self.assertEqual(planning.table(c,1)['total']['2026-11-01']['qty'],0)
            c.raw("INSERT INTO plan_items(account_id,nm_id) VALUES(1,44) ON CONFLICT(account_id,nm_id) DO NOTHING")
            api.plan_cash_set(1,api.CashCellIn(month=cell.month,field='loan_in',value=123),two,user,c)
            self.assertEqual(c.execute('SELECT value FROM draft_plan_cash WHERE plan_id=%s',(two,)).fetchone()['value'],123)
