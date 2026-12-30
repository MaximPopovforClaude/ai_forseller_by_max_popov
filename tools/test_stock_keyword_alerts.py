"""Three-module release: synthetic stock subscriptions and immutable keyword evidence on PostgreSQL."""
from datetime import datetime
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from psycopg import sql
import stometric.web
from stometric import bots, keyword_evidence as kw, news, stock_alerts
from tools.test_calendar import Standalone, Cursor, FIXTURE


class Database(Standalone):
    def raw(self, text):
        return super().raw(text.replace("row_to_json(t)", "row_to_json(t.*)"))

    def execute(self, query, args=()):
        if query.lstrip().startswith("WITH"):
            stmt = re.sub(r'%\((\w+)\)s', lambda m: sql.Literal(args[m[1]]).as_string(), query)
            self.raw(stmt.replace('%%','%')+';')
            out=Cursor([])
        else:
            out=super().execute(query,args)
        for row in out:
            if row.get('snap'):
                row['snap']=datetime.fromisoformat(row['snap'])
        out.rowcount=len(out.rows)
        return out


class StockAndKeywords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cluster=Path(cls.tmp.name)/'db'
        subprocess.run(['/usr/lib/postgresql/16/bin/initdb','-D',str(cluster),'-A','trust','--no-locale','--encoding=UTF8'],
                       capture_output=True,check=True)
        cls.db=Database(cluster,'batch')
        cls.db.raw('CREATE SCHEMA batch; SET search_path=batch;'+FIXTURE+'''
          CREATE TABLE notify_queue(id serial,user_id int,chat_id bigint,text text);
          CREATE TABLE collector_state(account_id int,collector text,last_ok_at timestamptz,cursor jsonb);
          CREATE TABLE sales(account_id int,nm_id bigint,sale_id text,sale_dt timestamp,warehouse_type text);
          CREATE TABLE balance_stock_runs(account_id int,source text,snap_at timestamptz);
          CREATE TABLE stocks_wb_snap(account_id int,nm_id bigint,snap_at timestamptz,quantity int);
          CREATE TABLE nomenclature(account_id int,nm_id bigint,vendor_code text,title text);
          CREATE TABLE oz_products(account_id int,sku bigint,offer_id text,name text);
          CREATE TABLE oz_postings(account_id int,sku bigint,posting_number text,scheme text);
          CREATE TABLE oz_transactions(account_id int,skus bigint[],op_day date,posting_number text,qty int,tx_type text);
          CREATE TABLE oz_stocks(account_id int,sku bigint,snap_at timestamptz,available int);
          CREATE TABLE shop_exclusions(account_id int,added_at timestamptz);
          CREATE TABLE app_settings(key text PRIMARY KEY,value jsonb);
          CREATE TABLE agg_state(account_id int,name text,covered_from date,covered_to date);
          INSERT INTO agg_state VALUES(10,'nm_day',current_date-10,current_date);
          CREATE TABLE agg_nm_day(account_id int,nm_id bigint,day date,data jsonb);
          CREATE TABLE agg_real_week(account_id int,data jsonb);
          CREATE TABLE query_months(workspace_id int,query text,month date,frequency numeric,fetched_at timestamptz DEFAULT now());
          CREATE TABLE wb_ad_daily_state(account_id int,advert_id bigint,day date,source text,data jsonb);
        ''')
        for filename in ['048_news.sql','039_wb_ad_keywords.sql','045_jam.sql','175_stock_alerts.sql','177_keyword_evidence.sql']:
            cls.db.raw(Path('stometric/migrations',filename).read_text())
        cls.db.raw("SET TIME ZONE 'Europe/Moscow';")

    def test_stock_zone_schemes_missing_and_reentry(self):
        c=self.db
        c.raw("""INSERT INTO sales VALUES(10,80,'S0',current_date-18,'Склад WB');
          INSERT INTO sales SELECT 10,80,'S'||i,current_date-1,'Склад WB' FROM generate_series(1,14) i;
          INSERT INTO sales SELECT 10,80,'SX'||i,current_date-1,'Склад продавца' FROM generate_series(1,10) i;
          INSERT INTO sales VALUES (10,90,'SU',current_date-1,NULL),(10,90,'SF',current_date-1,'Склад WB');
          INSERT INTO collector_state VALUES(10,'sales',now());""")
        for step,quantity in enumerate([7,5,8,7,7]):
            c.raw(f"""INSERT INTO balance_stock_runs VALUES(10,'stocks_wb',now()-interval '{10-step} minutes');
              INSERT INTO stocks_wb_snap SELECT 10,n,max(snap_at),{quantity} FROM balance_stock_runs CROSS JOIN
              (VALUES(80),(90)) AS names(n) WHERE source='stocks_wb' GROUP BY n;""")
            stock_alerts.observe(c,10,'stocks_wb',7)
            stock_alerts.observe(c,10,'stocks_wb',7)
        actual=c.execute("SELECT nm_id,data FROM news_events WHERE kind='stock_low' AND account_id=10").fetchall()
        self.assertEqual([(r['nm_id'],r['data']['days']) for r in actual],[(80,7),(80,7)])
        self.assertEqual(actual[0]['data']['speed'],1)

    def test_ozon_requires_matching_postings_and_scheme(self):
        c=self.db
        c.raw("""INSERT INTO collector_state VALUES(11,'oz_tx',now());
            INSERT INTO oz_transactions VALUES(11,'{80}',current_date-20,'past',1,'orders'),
              (11,'{80}',current_date-1,'P',14,'orders'), (11,'{80}',current_date-1,'other',80,'orders'),
              (11,'{90}',current_date-1,'missing',30,'orders');
            INSERT INTO oz_postings VALUES (11,80,'P','fbo'),(11,80,'other','fbs');
            INSERT INTO balance_stock_runs VALUES(11,'oz_stocks',now());
            INSERT INTO oz_stocks SELECT 11,sku,snap_at,6 FROM balance_stock_runs CROSS JOIN
              (VALUES(80),(90)) t(sku) WHERE account_id=11;""")
        stock_alerts.observe(c,11,'oz_stocks',7)
        rows=c.execute("SELECT nm_id,data FROM news_events WHERE account_id=11 AND kind='stock_low'").fetchall()
        self.assertEqual([(r['nm_id'],r['data']['days']) for r in rows],[(80,6)])

    def test_restock_and_personal_delivery(self):
        c=self.db
        c.raw("""INSERT INTO app_settings VALUES ('news_cc_last','0');
          INSERT INTO card_changes(account_id,nm_id,kind,field,old_value,new_value,detected_at) VALUES
          (10,81,'stock_level','FBS','10','16',now()),(10,81,'stock_level','FBS','10','15',now()),
          (10,81,'stock_level','FBS','0','3',now());
          INSERT INTO notify_settings(user_id,chat_id) VALUES(1,100);
          UPDATE notify_settings SET kinds='{"stock_restock":true}',notes=jsonb_build_object('stock_restock','<пользователь '||user_id||'>');
          UPDATE news_events SET notified=true;""")
        news.sync_changes(c);news.sync_changes(c)
        sent=[]
        with patch.object(news.auth,'shops_for',side_effect=lambda conn,u:[{'id':10,'title':'WB'}] if u['id'] in (1,2) else []), \
             patch('stometric.mrc_list.lookup',return_value={}),patch.object(bots,'notify',side_effect=lambda conn,uid,chat,msg,**kw:sent.append((uid,msg)) or True):
            self.assertEqual(news.send_pending(c),2)
            self.assertEqual(news.send_pending(c),0)
        for uid,msg in sent:
            self.assertIn(f'&lt;пользователь {uid}&gt;',msg)
            self.assertIn('+6 шт.',msg);self.assertNotIn('+5 шт.',msg);self.assertEqual(msg.count('снова в наличии'),1)
        self.assertFalse(news.kind_on({},'stock_low'))

    def test_keyword_windows_economy_and_immutability(self):
        c=self.db
        c.raw("""INSERT INTO card_changes(account_id,nm_id,kind,old_value,new_value,detected_at) VALUES
          (10,81,'ad_kw_status','{"value":"active"}','{"advert_id":12,"query":"Ключ","value":"excluded"}',now()),
          (10,81,'ad_kw_status','{"value":"active"}','{"advert_id":12,"query":"Ключ","value":"archived"}',now());
          INSERT INTO wb_ad_kw_daily(account_id,advert_id,nm_id,query,day,views,clicks,orders,spend,observed_fields)
          SELECT 10,12,81,'Ключ',(now() AT TIME ZONE 'Europe/Moscow')::date-i,NULL,2,1,20,'{views,clicks,orders,spend}'
          FROM generate_series(1,7) i;
          INSERT INTO wb_ad_daily_state SELECT account_id,advert_id,day,'campaign','{"fields":{"settings.payment_type":"cpc"}}' FROM wb_ad_kw_daily;
          UPDATE wb_ad_kw_daily SET views=0;
          INSERT INTO agg_nm_day SELECT 10,81,day,'{"orders":2,"orders_sum":400,"cost_orders":100,"commission_offer_orders":20,"logistics_orders":20}'
          FROM wb_ad_kw_daily;
          INSERT INTO agg_real_week VALUES(10,jsonb_build_object('nm_id',81,'deliveries',10,'returns',2,
              'date_from',current_date-12,'date_to',current_date-6));
          INSERT INTO query_months VALUES(1,'Ключ',date_trunc('month',(now() AT TIME ZONE 'Europe/Moscow'))-interval '1 month',1000);""")
        kw.restore(c,10)
        def evidence():
            return c.execute("SELECT kind,new_value FROM card_changes WHERE kind='ad_kw_status' ORDER BY id").fetchall()
        rows=evidence(); m=rows[0]['new_value']['metrics']
        self.assertEqual((m['frequency'],m['views'],m['clicks'],m['orders'],m['spend'],m['days'],m['profit']),(1000,None,14,7,140,7,574))
        self.assertIs(m['candidate'],True);self.assertFalse(rows[1]['new_value']['metrics']['candidate'])
        self.assertIs(m['history'],True)
        note = kw.board_fields(rows[0])['note']
        self.assertNotIn('Восстановлено из истории', note)
        self.assertIn('клики 14 · заказы 7 · расход 140 ₽', note)
        c.raw('UPDATE wb_ad_kw_daily SET spend=999;');kw.restore(c,10)
        self.assertEqual(evidence(),rows)
