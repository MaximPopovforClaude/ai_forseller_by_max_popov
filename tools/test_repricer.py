"""Repricer acceptance on synthetic inputs. No marketplace credentials or live price changes."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID,uuid4

import stometric.web
from fastapi import HTTPException
from pydantic import ValidationError
from stometric import actions, api_repricer as api, repricer as rp, repricer_apply as ex
from stometric import repricer_engine as engine, repricer_prices as prices, repricer_slots as slots
from tools.test_calendar import Standalone

MIG=Path(__file__).resolve().parents[1]/'stometric/migrations'


class Rules(unittest.TestCase):
    def test_only_human(self):
        for user,headers in [({'_mcp':{'id':1}},{}),({'id':2},{'authorization':'Bearer example'}),({'id':2},{'sec-fetch-site':'cross-site'})]:
            with self.assertRaises(HTTPException): api.human(SimpleNamespace(headers=headers),user)

    def test_automatic_rejected_before_database(self):
        for bad in ({'price_mode':'auto'},{'mode':'auto'},{'auto':True}):
            with self.assertRaises(actions.ActionDenied): actions.save_block(None,1,'prices',True,bad,2)
        with self.assertRaises(actions.ActionDenied):
            actions.wb_write(None,1,'prices','POST','prices','/api/v2/upload/task',{},uid=2,by_ai=True,repricer_quote='x')
        with self.assertRaises(actions.ActionDenied):
            actions.wb_write(None,1,'prices','POST','prices','/api/v2/upload/task',{},uid=2)
        self.assertEqual(actions.BLOCKS['prices']['defaults']['price_mode'],'confirm')

    def test_live_price_all_sizes_same_currency(self):
        good={'sizes':[{'price':1500,'discountedPrice':1200}],'discount':20,'currencyIsoCode4217':'RUB'}
        self.assertEqual(prices.price_from_good(good),(1500,20,1200))
        for changes in ({'sizes':[]},{'editableSizePrice':True},{'currencyIsoCode4217':'KZT'},
                        {'sizes':good['sizes']+[{'price':1600,'discountedPrice':1280}]}):
            self.assertIsNone(prices.price_from_good({**good,**changes}))

    def test_intervals_and_floor(self):
        now=datetime(2026,11,21,0,15,tzinfo=rp.MSK)
        self.assertEqual(slots.measurement(now),(date(2026,11,20),11))
        self.assertIsNone(slots.measurement(now.replace(hour=1)))
        self.assertEqual(slots.measurement(now.replace(hour=13)),(now.date(),5))
        bands=slots.bands_of({})
        self.assertEqual([slots.quote_price(1000,v,bands,980)[0] for v in (0,99,110,145)],[980,1000,1020,1040])

    def test_scope_of_input(self):
        for change in ({'season':[1]},{'bands':[{'from':10,'to':20,'dir':'up','pct':2}]},{'margin':float('nan')},{'auto':True}):
            with self.assertRaises(ValidationError):api.Campaign(**{**rp.defaults(date.today()),**change})

    def test_calculate_growth_control_hold_and_profit(self):
        day=date(2026,11,21)
        dates=[(day-timedelta(days=i)).isoformat() for i in range(45,0,-1)]
        art={'sku':{'nm':{101},'c':dict.fromkeys(dates,20),'p':dict.fromkeys(dates,1000)}}
        meta={'rows':[{'a':'sku','anchor':1000}], 'start':day.isoformat(),'end':(day+timedelta(days=28)).isoformat(),
              'floor_pct':15,'june_orders_day':20,'target_pct':10}
        def calc(extra=None,inputs=None,stock=500):
            out,state,_,_=engine.calculate(day,{**meta,**(extra or {})},art,{'sku':stock},{'sku':1000},{},
                   {'arts':{},'meta':{}},{'photos':{'sku':2},**(inputs or {})})
            return out[0]
        self.assertEqual(calc({'ctrl':['sku']})['kind'],'ctrl')
        self.assertEqual(calc(inputs={'holds':{'sku':{'from':day.isoformat(),'until':(day+timedelta(days=2)).isoformat(),'why':'fixture'}}})['kind'],'skip')
        self.assertEqual(calc()['kind'],'up')
        self.assertGreater(calc()['new_price'],1000)
        self.assertEqual(calc(inputs={'photos':{'sku':0}})['kind'],'off')


class Database(Standalone):
    def raw(self,text):
        if 'FROM t) TO STDOUT' in text: return super().raw(text)
        return super().raw(text.replace('row_to_json(t)', 'row_to_json(rp_fixture_row)').replace(') t) TO STDOUT',') rp_fixture_row) TO STDOUT'))

    def execute(self, query,args=()):
        q=query.strip()
        if q.startswith("WITH "): q=f"SELECT * FROM ({q}) nested"
        cur=super().execute(q,args)
        for r in cur.rows:
            for k in ('updated_at','last_ok_at','snap_at','created_at','calculated_at','sent_at','checked_at'):
                if isinstance(r.get(k),str):r[k]=datetime.fromisoformat(r[k])
            for k in ('d','row_date','valid_from','until_day'):
                if r.get(k):r[k]=date.fromisoformat(r[k])
        return cur


@unittest.skipUnless(os.environ.get("REPRICER_TEST_PG")=="1","enable disposable PostgreSQL")
class Ledger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.cluster=Path(cls.tmp.name)/'pg'
        subprocess.run(['/usr/lib/postgresql/16/bin/initdb','-D',str(cls.cluster),'-A','trust','-U','test',
                        '--no-locale','-E','UTF8'],check=True,capture_output=True)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()

    def setUp(self):
        schema='rp_'+uuid4().hex
        self.c=Database(self.cluster,schema)
        self.c.raw(f'CREATE SCHEMA {schema}; SET search_path={schema};')
        for prefix in ('001_','002_','007_','040_','049_','052_','054_','077_'):
            self.c.raw(next(MIG.glob(prefix+'*')).read_text())
        self.c.raw("""ALTER TABLE accounts ADD COLUMN marketplace text DEFAULT 'wb';
          CREATE TABLE shop_exclusions(account_id int,kind text,value text,added_at timestamptz);
          CREATE TABLE balance_stock_runs(account_id int,source text,snap_at timestamptz,row_count int);
          CREATE TABLE service_news(title text,body text,tabs text[]);
          INSERT INTO users(id,email) VALUES(5,'editor@fixture.invalid'),(6,'viewer@fixture.invalid');
          INSERT INTO workspaces(id,name) VALUES(700,'fixture');
          INSERT INTO memberships(user_id,workspace_id,role) VALUES(5,700,'editor'),(6,700,'viewer');
          INSERT INTO accounts(id,name,token_env,workspace_id) VALUES(77,'fixture','unused',700);
          INSERT INTO account_write_tokens(account_id,enc,info,agreed) VALUES(77,''::bytea,'{"scopes":["Цены и скидки"]}','fixture');
          INSERT INTO nomenclature(account_id,nm_id,vendor_code,data) VALUES(77,101,'SKU','{"photos":[1]}');
          INSERT INTO action_blocks(account_id,block,enabled,settings) VALUES(77,'prices',true,'{"price_mode":"confirm"}');""")
        self.c.raw(next(MIG.glob('162_*')).read_text())
        self.now=datetime.now(rp.MSK); self.cfg=rp.defaults(self.now.date())
        rp.save_campaign(self.c,77,self.cfg)
        rp.save_item(self.c,77,101,api.Item(strategy='growth',anchor=1000).model_dump(mode='json'))
        self.details={'base':1000,'discount':10,'seller':900,'new_base':750,'new_seller':675,'gaps':[],'strategy':'growth'}
        self.q=self.c.execute("""INSERT INTO repricer_quotes(account_id,nm_id,day,revision,digest,details)
            SELECT account_id,101,%s,revision,'fixture',%s FROM repricer_campaigns RETURNING id""",
            (self.now.date(),json.dumps(self.details))).fetchone()['id']
        self.c.execute("UPDATE repricer_items SET quote_id=%s",(self.q,))
        for target,rv in [('stometric.actions.can_write',None),('stometric.cards._day_max_final',900),('stometric.repricer_prices.live',(1000,10,900))]:
            p=patch(target,return_value=rv); p.start(); self.addCleanup(p.stop)

    def consent(self,p):
        return api.Consent(nonce=p['nonce'],quote=self.q,nm=101,confirmed=True,base=1000,new_base=750,discount=10,ack=True,typed_price=675)

    def test_confirmed_once_and_duplicate(self):
        p=ex.preview(self.c,77,5,self.q)
        self.assertTrue(p['type_price'])
        consent=self.consent(p)
        body={'data':[{'nmID':101,'price':750,'discount':10}]}
        for uid,changed in [(6,consent),(5,consent.model_copy(update={'new_base':740})),
                            (5,consent.model_copy(update={'typed_price':674})),(5,consent.model_copy(update={'ack':False}))]:
            with self.assertRaises(actions.ActionDenied): ex.consume_dispatch(self.c,77,uid,changed,body)
        with patch('stometric.actions._write_token',return_value='fixture'),patch('stometric.actions.split',return_value=False),patch(
            'stometric.actions.write_info',return_value={'scopes':['Цены и скидки']}),patch('stometric.wb.WB._wait_slot'),patch(
            'stometric.actions.httpx.request') as send:
            send.return_value.status_code=200; send.return_value.content=b'fixture';send.return_value.json.return_value={'data':{'id':82},'error':False}
            self.assertEqual(ex.submit(self.c,77,5,consent),{'status':'sent','wb_id':82})
            with self.assertRaises(actions.ActionDenied):ex.submit(self.c,77,5,consent)
            self.assertEqual(send.call_count,1)
        goods={'uploadID':82,'historyGoods':[{'nmID':101,'price':750,'discount':10,'status':2,'errorText':''}]}
        with patch('stometric.repricer_prices.read',return_value=goods),patch('stometric.repricer_prices.live',return_value=(750,10,675)):
            self.assertEqual(ex.reconcile(self.c,77,self.q)['status'],'applied')

    def test_uncertain_response_blocks_replay(self):
        import httpx
        consent=self.consent(ex.preview(self.c,77,5,self.q))
        with patch('stometric.actions._write_token',return_value='fixture'),patch('stometric.actions.split',return_value=False),patch(
            'stometric.actions.write_info',return_value={'scopes':['Цены и скидки']}),patch('stometric.wb.WB._wait_slot'),patch(
            'stometric.actions.httpx.request',side_effect=httpx.ReadTimeout('synthetic')) as send:
            with self.assertRaises(actions.ActionDenied):ex.submit(self.c,77,5,consent)
            self.assertEqual(ex.reconcile(self.c,77,self.q)['status'],'uncertain')
            with self.assertRaises(actions.ActionDenied):ex.preview(self.c,77,5,self.q)
            self.assertEqual(send.call_count,1)

    def test_expiry_and_new_revision(self):
        consent=self.consent(ex.preview(self.c,77,5,self.q))
        self.c.raw("UPDATE repricer_approvals SET expires_at=now()-interval '1 second';")
        with self.assertRaises(actions.ActionDenied):ex.consume_dispatch(self.c,77,5,consent,{'data':[{'nmID':101,'price':750,'discount':10}]})
        rp.invalidate(self.c,77)
        with self.assertRaises(actions.ActionDenied):ex.preview(self.c,77,5,self.q)

    def test_revoked_and_stale(self):
        p=ex.preview(self.c,77,5,self.q)
        consent=self.consent(p)
        self.c.raw("UPDATE action_blocks SET settings='{\"price_mode\":\"suggest\"}',updated_at=now();")
        with self.assertRaises(actions.ActionDenied):ex.submit(self.c,77,5,consent)
        self.c.raw("UPDATE action_blocks SET settings='{\"price_mode\":\"confirm\"}',updated_at=now();")
        with self.assertRaises(actions.ActionDenied):ex.consume_dispatch(self.c,77,5,consent,{'data':[{'nmID':101,'price':750,'discount':10}]})
        with patch('stometric.repricer_prices.live',return_value=(999,10,899.1)),self.assertRaises(actions.ActionDenied):ex.preview(self.c,77,5,self.q)
        self.c.raw("UPDATE accounts SET actions_paused=true;")
        with self.assertRaises(actions.ActionDenied):ex.preview(self.c,77,5,self.q)
        self.c.raw("UPDATE accounts SET actions_paused=false;UPDATE memberships SET shop_ids='{9}' WHERE user_id=5;")
        with self.assertRaises(actions.ActionDenied):ex.preview(self.c,77,5,self.q)

    def test_real_queries_all_strategies_and_no_send(self):
        c=self.c; today=self.now.date()
        c.raw("""INSERT INTO stocks_wb_snap(account_id,snap_at,nm_id,warehouse,quantity,data)
            VALUES(77,now(),101,'Склад WB РФ',500,'{}');
            INSERT INTO balance_stock_runs SELECT 77,'stocks_wb',snap_at,1 FROM stocks_wb_snap;
            INSERT INTO collector_state(account_id,collector,last_ok_at) VALUES(77,'orders',now()),(77,'ad_stats',now());
            INSERT INTO prices_snap(account_id,snap_at,nm_id,size_id,price,discount,discounted_price,data)
            VALUES(77,now(),101,1,1000,0,1000,'{"currencyIsoCode4217":"RUB"}');""")
        c.execute("""INSERT INTO orders(account_id,srid,order_dt,last_change_dt,nm_id,is_cancel,price_with_disc,data)
           SELECT 77,f::text,f,f,101,false,1000,'{}'::jsonb FROM generate_series(%s::date-45,%s::timestamp,interval '1 hour') f""",(today,today))
        c.execute("INSERT INTO tax_settings(account_id,valid_from,regime,rate) VALUES(77,%s,'УСН доход',0.06)",(today-timedelta(days=60),))
        c.execute("INSERT INTO cost_price(account_id,nm_id,valid_from,cost) VALUES(77,101,%s,400)",(today-timedelta(days=60),))
        c.execute("""INSERT INTO raw_rows(account_id,source,row_key,row_date,data) SELECT 77,'realization_daily',f::text,f,
          '{"nmId":101,"docTypeName":"продажа","sellerOperName":"продажа","quantity":10,"retailPriceWithDisc":1000,"retailAmount":10000,"forPay":8000}'
          FROM generate_series(%s::date-14,%s::date-1,interval '1 day') f""",(today,today))
        c.execute("""INSERT INTO agg_nm_day(account_id,nm_id,day,data) SELECT 77,101,f,'{"ads":5,"ad_clicks":5,"ad_orders":1,"orders_sum":10000}'
          FROM generate_series(%s::date-14,%s::date-1,interval '1 day') f""",(today,today))
        c.execute("""INSERT INTO raw_rows(account_id,source,row_key,row_date,data) SELECT 77,'ad_stats',f::text,f,
          '{"advertId":321,"apps":[{"nms":[{"nmId":101,"sum":5,"orders":2,"clicks":5},{"nmId":201,"sum":0,"orders":1,"clicks":1}]}]}'
          FROM generate_series(%s::date-14,%s::date-1,interval '1 day') f""",(today,today))
        c.execute("INSERT INTO wb_promotions(account_id,promo_id,name,start_at,end_at) VALUES(77,15,'Fixture',now()-interval '1 day',now()+interval '1 day')")
        c.execute("INSERT INTO wb_promo_items(account_id,promo_id,nm_id,in_action,plan_price) VALUES(77,15,101,true,1200)")
        with patch('stometric.actions.wb_write' ,side_effect=AssertionError('unexpected upload')):
            for strategy in ('growth','profit','orders'):
                rp.save_item(c,77,101,api.Item(strategy=strategy,anchor=1000,stock_day=today,ff=200,inbound=10).model_dump(mode='json'))
                rp.refresh(c,77,now=self.now,force=True)
                out=rp.board(c,77)['rows'][0]['details']
                self.assertEqual(out['strategy'],strategy)
                if strategy in ('growth','profit'): self.assertEqual(out['gaps'],[])
                if strategy=='profit': self.assertIsNotNone(out['target_margin'])
                if strategy=='orders': self.assertTrue(out['gaps'])                  
            midday=self.now.replace(hour=13,minute=0,second=0,microsecond=0)
            yesterday=today-timedelta(days=1)
            c.execute("INSERT INTO repricer_anchors VALUES(77,101,%s,%s,1000)",
                      (yesterday,midday.replace(hour=23,minute=50)-timedelta(days=1)))
            rp.refresh(c,77,now=midday,force=True)
            plan=rp.board(c,77)['rows'][0]['details']['plan']
            self.assertEqual((plan['last'],plan['base']),(5,1000))
            self.assertGreater(plan['forecast'],0)
        self.assertTrue(rp.history(c,77,101)['quotes'])


if __name__=='__main__':unittest.main()
