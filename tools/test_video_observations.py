"""End-to-end on disposable SQL, local synthetic media and an in-memory Higgsfield simulator."""
import json
import subprocess
import tempfile
import unittest
import httpx
from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError
from uuid import uuid4

import stometric.web
from PIL import Image
from fastapi import HTTPException
from stometric import api_product_video as api, photos, product_observations as obs, product_video as v, video_media as media
from tools.test_calendar import Cursor, Standalone

NOW = datetime(2026,11,20,8,tzinfo=timezone.utc)
MIGRATION = Path('stometric/migrations/161_product_video_and_observations.sql').read_text()


class VideoCostTests(unittest.TestCase):
    def test_frame_upload_uses_storage_mime_and_honors_confirmation_failure(self):
        for confirmed, ok in (({'results':[{'media_id':'slot','status':'confirmed'}]},True),
                              ({'error':'refused'},False),({'results':[]},False),
                              ({'results':[{'media_id':'other','status':'confirmed'}]},False)):
            client = Mock()
            client.call.side_effect = [{'uploads':[{'media_id':'slot','upload_url':'https://test.invalid/upload',
                                                    'content_type':'image/png'}]},confirmed]
            with self.subTest(confirmed=confirmed), patch.object(httpx,'put',return_value=httpx.Response(200)) as put:
                if ok:
                    self.assertEqual(v.hf.upload(client,b'frame','image/webp','frame.png'),'slot')
                else:
                    with self.assertRaises(v.hf.HFServiceError):
                        v.hf.upload(client,b'frame','image/webp','frame.png')
                self.assertEqual(put.call_args.kwargs['headers'],{'Content-Type':'image/png'})

    def test_issuing_and_refreshing_shop_access_targets_the_same_mcp(self):
        db = MagicMock()
        saved_state = {'ws':1,'uid':1,'at':v.hf.time.time(),'v':'test verifier'}
        db.execute.return_value.fetchone.side_effect = [{'value':saved_state}, {'enc':b'fixture','connection_id':'grant-a'}]
        from stometric import vault
        result = httpx.Response(200,json={'access_token':'test access','refresh_token':'test refresh','expires_in':3600})
        with (patch.object(v.hf,'_client_id',return_value='test client'), patch.object(v.hf,'_save') as save,
              patch.object(httpx,'post',return_value=result) as post,
              patch.object(vault,'decrypt',return_value=json.dumps({'exp':0,'refresh':'test refresh'}))):
            self.assertEqual(v.hf.callback(db,'test state','test code'),1)
            self.assertEqual(v.hf._token(db,1),('test access','grant-a'))
        self.assertEqual(save.call_count,2)
        forms = [call.kwargs['data'] for call in post.call_args_list]
        self.assertEqual([f['grant_type'] for f in forms],['authorization_code','refresh_token'])
        self.assertEqual([f['resource'] for f in forms],[v.hf.MCP,v.hf.MCP])

    def provider(self, reply):
        client = v.hf.Client.__new__(v.hf.Client)
        client._video_quote_method = ('estimate_video_cost', {})
        client._rpc = Mock(return_value=reply)
        return client

    def legacy_tool(self):
        flag = {'type':'boolean','description':'If true, return the cost in credits without submitting any job.'}
        return {'name':'generate_video','inputSchema':{'required':['params','context'],'properties':{
            'params':{'type':'object','properties':{'get_cost':flag}}}}}

    def test_quote_uses_negotiated_session_and_prefers_dedicated_tool_on_later_page(self):
        methods = []
        ids = set()
        def post(url, *, headers, json, timeout):
            method = json['method']
            methods.append(method)
            if 'id' in json:
                self.assertNotIn(json['id'], ids)
                ids.add(json['id'])
            if method == 'initialize':
                return httpx.Response(200, headers={'mcp-session-id':'fixture'},
                    json={'jsonrpc':'2.0','id':json['id'],'result':{'protocolVersion':'2025-06-18'}})
            self.assertEqual(headers['MCP-Protocol-Version'],'2025-06-18')
            self.assertEqual(headers['Mcp-Session-Id'],'fixture')
            if method == 'notifications/initialized':
                self.assertNotIn('id',json)
                return httpx.Response(202)
            if method == 'tools/list':
                catalog = {'tools':[self.legacy_tool()],'nextCursor':'page2'} if not json['params'] else {
                    'tools':[{'name':'estimate_video_cost'}]}
                return httpx.Response(200,json={'id':json['id'],'result':catalog})
            self.assertEqual(json['params'],{'name':'estimate_video_cost','arguments':{
                'params':{**v.params('kling3_0',5), 'prompt':v.hf.QUOTE_PROMPT}}})
                                                                    
            result = ('data: {"jsonrpc":"2.0","result":{"structuredContent":{"cost":{"credits_exact":6.25}}},"id":'
                      + str(json['id']) + '}\r\n\r\ndata: {"method":"notifications/message"}\r\n\r\n')
            return httpx.Response(200,headers={'content-type':'text/event-stream'},text=result)
        with patch.object(v.hf,'shop_ws',return_value=1), patch.object(v.hf,'_token',return_value=('fixture','grant-a')), patch.object(httpx,'post',side_effect=post):
            client = v.hf.Client(None,1)
            for _ in range(2):
                self.assertEqual(v.cost(client,v.params('kling3_0',5)),Decimal('6.25'))
        self.assertEqual(methods,['initialize','notifications/initialized','tools/list','tools/list','tools/call','tools/call'])

    def test_legacy_estimate_only_with_explicit_no_job_contract(self):
        legacy = self.legacy_tool()
        settings = v.params('kling3_0',5)
        client = self.provider(None)
        client._video_quote_method = None
        client._rpc.side_effect = [
            {'result':{'tools':[legacy]}},
            {'result':{'structuredContent':{'cost':{'credits_exact':'6.25'}}}}]
        self.assertEqual(v.cost(client,settings),Decimal('6.25'))
        args = client._rpc.call_args.args[1]
        self.assertEqual(args['name'],'generate_video')
        self.assertEqual(args['arguments'],{'params':{**settings,'prompt':v.hf.QUOTE_PROMPT,'get_cost':True},
                                            'context':'Price estimate only'})
        self.assertNotIn('get_cost',settings)

    def test_legacy_method_without_verified_price_mode_never_called(self):
        for flag in ({}, {'type':'boolean'}, {'type':'string','description':'return cost without submitting a job'},
                     {'type':'boolean','description':'get_cost is ignored; use the estimate tool instead'},
                     {'type':'boolean','description':'If false, return cost without submitting a job.'}):
            legacy = self.legacy_tool()
            legacy['inputSchema']['properties']['params']['properties']['get_cost'] = flag
            client = self.provider({'result':{'tools':[legacy]}})
            client._video_quote_method = None
            with self.subTest(flag=flag), self.assertRaisesRegex(v.hf.HFServiceError,'подтверждённым режимом'):
                v.cost(client,v.params('kling3_0',5))
            client._rpc.assert_called_once_with('tools/list',{})

    def test_nullable_legacy_flag_in_local_reference_and_no_external_refs(self):
        tool = self.legacy_tool()
        schema = tool['inputSchema']
        params = schema['properties']['params']
        flag = params['properties']['get_cost']
        del flag['type']
        flag['anyOf'] = [{'type':'null'},{'type':'boolean'}]
        schema['$defs'] = {'VideoParams':params}
        schema['properties']['params'] = {'$ref':'#/$defs/VideoParams'}
        self.assertTrue(v.hf._declares_price_only(tool))
        schema['properties']['params'] = {'$ref':'https://example.invalid/schema'}
        self.assertFalse(v.hf._declares_price_only(tool))

    def test_catalog_cycle_stops_before_legacy_and_quote_refusal_never_falls_back(self):
        client = self.provider({'result':{'tools':[self.legacy_tool()],'nextCursor':'loop'}})
        client._video_quote_method = None
        with self.assertRaisesRegex(v.hf.HFServiceError,'каталог'):
            v.cost(client,v.params('kling3_0',5))
        self.assertEqual([c.args[0] for c in client._rpc.call_args_list],['tools/list','tools/list'])
        client = self.provider(None)
        client._video_quote_method = None
        client._rpc.side_effect = [{'result':{'tools':[self.legacy_tool(),{'name':'estimate_video_cost'}]}},
            {'result':{'isError': True,'structuredContent':{'error':'refused'},'content':[{'type':'text','text':'insufficient_scope fixture'}]}}]
        with self.assertRaisesRegex(v.hf.HFServiceError,'403'):
            v.cost(client,v.params('kling3_0',5))
        self.assertEqual(client._rpc.call_count,2)

    def test_kling_quote_in_structured_and_text_responses(self):
        settings = v.params('kling3_0', 5)
        price = {'credits': 6.25, 'credits_exact': 6.25}
        line = 'Cost preflight for kling3_0: 6.25 credits (6.25 exact). No job submitted.'
        for value in (line, json.dumps({'cost': price})):
            content = [{'type':'text','text':value}, {'type':'text','text':'quote_ref example: fixture'}]
            for reply in ({'content':content}, {'content':content,'structuredContent':{'cost':price}}):
                client = self.provider({'result':reply})
                self.assertEqual(v.cost(client, settings), Decimal('6.25'))
                client._rpc.assert_called_once_with('tools/call', {'name':'estimate_video_cost','arguments':{
                    'params':{**settings, 'prompt':v.hf.QUOTE_PROMPT}}})

    def test_cover_estimate_route_uses_discovered_contract_without_submitting(self):
        opts = api.Estimate(revision=2, model='kling3_0', cover_seconds=5, target=2)
        row = dict(revision=2, state='done', model=opts.model, cover_seconds=5, clips={})
        schema = {'properties':{'params':{'$ref':'#/$defs/JSON'}, 'context':{'type':'string'}},
                  '$defs':{'JSON':{'type':'string'}}, 'required':['params','context']}
        def rpc(method, body):
            if method == 'tools/list':
                return {'result':{'tools':[{'name':'estimate_video_cost','inputSchema':schema}]}}
            self.assertEqual((method,body['name']), ('tools/call','estimate_video_cost'))
            args = body['arguments']
            if not args.get('context') or not isinstance(args['params'], str):
                return {'result':{'isError':True,'content':[{'type':'text','text':'Field required: context'}]}}
            self.assertEqual(json.loads(args['params']), {**v.params(opts.model,5),'prompt':v.hf.QUOTE_PROMPT})
            return {'result':{'structuredContent':{'cost':{'credits_exact':6.25}}}}
        client = self.provider(None)
        client._video_quote_method = None
        client._rpc.side_effect = rpc
        with patch.object(api,'project') as scope, patch.object(v,'get',return_value=row), patch.object(v.hf,'Client',return_value=client):
            self.assertEqual(api.estimate(3,1,opts,u={'id':2},c=None), {'credits':Decimal('6.25')})
        scope.assert_called_once_with(None,{'id':2},3,1,True)
        self.assertEqual(client._rpc.call_count,2)

    def test_final_clip_quote_retains_model_options_brief_and_start_frame(self):
        settings = {**v.params('kling3_0',5),'prompt':'approved brief','medias':[{'role':'start_image','value':'fixture'}]}
        for schema in ({'properties':{'model':{}}}, {'properties':{'params':{'type':'string'}}},
                       {'properties':{'params':{'anyOf':[{'type':'object'},{'type':'null'}]}}}):
            args = v.hf._quote_arguments('estimate_video_cost',schema,settings)
            payload = args.get('params',args)
            self.assertEqual(json.loads(payload) if isinstance(payload,str) else payload, settings)
        restricted = {'properties':{'params':{'type':'object','additionalProperties':False,'properties':{'model':{}}}}}
        with self.assertRaisesRegex(v.hf.HFServiceError,'настройки'):
            v.hf._quote_arguments('estimate_video_cost',restricted,settings)
        self.assertEqual(v.hf._quote_arguments('estimate_video_cost',restricted,{'model':'kling3_0'}),
                         {'params':{'model':'kling3_0'}})
        client = self.provider(None)
        client._video_quote_method = ('estimate_video_cost',{'properties':{'params':{}},'required':['account']})
        with self.assertRaisesRegex(v.hf.HFServiceError,'дополнительных параметров'):
            v.cost(client,settings)
        client._rpc.assert_not_called()

    def test_unconfirmed_prices_give_no_credit_limit(self):
        settings = v.params('kling3_0', 5)
        for reply in ({'cost':{}}, {'cost':{'credits_exact':'NaN'}}, {'cost':{'credits':-1}},
                      {'text':'Cost preflight for kling2_6: 3 credits (3 exact). No job submitted.'},
                      {'text':'6.25 credits'}, {'credits':6.25}, []):
            with self.subTest(reply=reply), self.assertRaisesRegex(v.VisualError, 'нет подтверждённой стоимости'):
                v.cost(Mock(call=Mock(return_value=reply)), settings)
        self.assertEqual(v.cost(Mock(call=Mock(return_value={'cost':{'credits_exact':0}})),settings),0)

    def test_quote_errors_explain_action_without_raw_provider_text(self):
        for reply, message in [
                ({'error':{'code':-32601,'message':'internal fixture'}}, 'недоступен метод'),
                ({'error':{'code':-32602,'message':'Invalid argument: context fixture'}}, 'context'),
                ({'result':{'isError':True,'structuredContent':{'error':{'status_code':502,'message':'fixture'}}}}, 'HTTP 502'),
                ({'result':{'isError':True,'structuredContent':{'error':'active subscription required fixture'}}}, 'подписку'),
                ({'result':{'isError':True,'structuredContent':{'error':'select a workspace fixture'}}}, 'пространство'),
                ({'result':{'isError':True,'content':[{'type':'text','text':'validation error: internal fixture'}]}}, 'параметры'),
                ({'result':{'structuredContent':{'error':'internal fixture'}}}, 'отклонил запрос')]:
            with self.assertRaises(HTTPException) as raised:
                api.call(v.cost, self.provider(reply), v.params('kling3_0',5))
            self.assertIn(message,raised.exception.detail)
            self.assertNotIn('fixture',raised.exception.detail)
        for ref in ('b83b3d86-c032-46ed-a61d-00583dc24b65','private fixture'):
            client = self.provider({'error':{'code':-32042,'message':'private fixture'}})
            client._last_request_id = ref
            with self.assertRaises(v.hf.HFServiceError) as err:
                v.cost(client,v.params('kling3_0',5))
            self.assertIn('код MCP -32042', str(err.exception))
            self.assertIn('UTC', str(err.exception))
            self.assertNotIn('fixture', str(err.exception))
            self.assertEqual('ID запроса' in str(err.exception), ref.startswith('b83'))
        for failure, expected in [(v.hf._http_problem(401),'Подключи'), (v.hf._http_problem(429),'429'),
                                  (httpx.ReadTimeout('internal fixture'),'вовремя')]:
            with self.assertRaises(HTTPException) as raised:
                api.call(v.cost, Mock(call=Mock(side_effect=failure)), v.params('kling3_0',5))
            self.assertIn(expected, raised.exception.detail)
            self.assertNotIn('fixture',raised.exception.detail)


class TestDb(Standalone):
    def execute(self, sql,args=()):
        rows = super().execute(sql,args)
        for row in rows.rows:
            if 'observed_at' in row:
                row['observed_at']=datetime.fromisoformat(row['observed_at'])
            for key in ('reserved','credit_limit'):
                if key in row:
                    row[key]=Decimal(str(row[key]))
        return rows


class Observations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.cluster=Path(cls.temp.name)/'pg'
        subprocess.run(['/usr/lib/postgresql/16/bin/initdb','-D',cls.cluster,'-A','trust','--no-locale','--encoding=UTF8'],
                       check=True,capture_output=True)

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.c=c=TestDb(self.cluster,'case_'+uuid4().hex)
        c.raw(f"""CREATE SCHEMA {c.schema}; SET search_path={c.schema};
          CREATE TABLE accounts(id int PRIMARY KEY); CREATE TABLE users(id int PRIMARY KEY);
          CREATE TABLE nomenclature(account_id int,nm_id bigint,vendor_code text);
          CREATE TABLE service_news(title text,body text,tabs text[]);
          CREATE TABLE vis_projects(id serial PRIMARY KEY,account_id int,nm_id bigint,archived boolean,title text);
          CREATE TABLE vis_files(id int PRIMARY KEY,account_id int,project_id int,kind text,path text,name text,mime text,sha text,origin text,meta jsonb DEFAULT '{{}}');
          CREATE TABLE photo_snaps(id serial PRIMARY KEY,nm_id bigint,source text,slots jsonb,sig text,taken_at timestamptz DEFAULT now());
          CREATE TABLE photo_events(nm_id bigint,snap_id int,prev_id int,day date,summary text,detail jsonb);
          CREATE TABLE card_changes(account_id int,nm_id bigint,kind text,field text,source text,
                 detected_at timestamptz DEFAULT now(),old_value jsonb,new_value jsonb);
          CREATE TABLE balance_stock_runs(account_id int,source text,snap_at timestamptz,row_count int,PRIMARY KEY(account_id,source,snap_at));
          CREATE TABLE stocks_wb_snap(account_id int,nm_id bigint,snap_at timestamptz,quantity numeric);
          CREATE TABLE stocks_seller_snap(LIKE stocks_wb_snap); CREATE TABLE oz_stocks(account_id int,sku bigint,snap_at timestamptz,available numeric);
          INSERT INTO accounts VALUES(1),(2); INSERT INTO users VALUES(1);
          INSERT INTO vis_projects VALUES(1,1,11,false);
          INSERT INTO vis_files VALUES(1,1,1,'render','test'); INSERT INTO nomenclature VALUES(1,11),(2,22);
        """+MIGRATION)
        c.raw(MIGRATION)
        self.assertEqual(c.execute('SELECT count(*) n FROM service_news').fetchone()['n'],0)
        setup_quote = Path('stometric/migrations/174_prepare_video_cover_before_quote.sql').read_text()
        c.raw(setup_quote)
        c.raw(setup_quote)
        self.assertEqual(c.execute('SELECT count(*) n FROM service_news').fetchone()['n'],0)

        c.raw(Path('stometric/migrations/176_video_library.sql').read_text())
        c.raw(Path('stometric/migrations/179_visual_inputs.sql').read_text())

    def test_stock_runs_missing_rows_threshold_rollover_and_duplicate(self):
        for i,qty in enumerate([0,3,8,14,0,None,40]):
            snap=NOW+timedelta(minutes=i)
            for table,source in [('stocks_wb_snap','stocks_wb'),('stocks_seller_snap','stocks_seller'),('oz_stocks','oz_stocks')]:
                shop = 2 if source=='oz_stocks' else 1
                self.c.execute(f'INSERT INTO {table} VALUES(%s,11,%s,%s)',(shop,snap,qty))
                obs.finish_stocks(self.c,shop,source,snap,1)
                obs.finish_stocks(self.c,shop,source,snap,1)
        records=self.c.execute('SELECT field,old_value,new_value,source FROM card_changes ORDER BY detected_at').fetchall()
        for scheme,market in [('FBO','wb'),('FBS','wb'),('FBO','ozon')]:
            found=[(r['old_value'],r['new_value']) for r in records if r['field']==scheme and r['source']==market]
            self.assertEqual(found,[(0,3),(8,14),(14,0)])
        self.assertIn('пополнение +6',obs.stock_label('FBS',8,14))

    def test_only_explicit_review_states(self):
        for minute,status in [(0,'off'),(1,'on'),(1,'on'),(2,'paused'),(3,'off'),(0,'on')]:
            obs.observe_points(self.c,1,{11:status},NOW+timedelta(minutes=minute))
        self.assertEqual([r['new_value'] for r in self.c.execute('SELECT new_value FROM card_changes ORDER BY detected_at')],['on','paused','off'])
        with self.assertRaises(ValueError): obs.observe_points(self.c,1,{22:'on'})
        with self.assertRaises(ValueError): obs.point_rows([['Артикул WB','Баллы за отзывы','Название акции'],[11,'активны','test']])
        self.assertEqual(obs.point_rows([['Артикул WB','Баллы за отзывы'],[11,'выключены']]),{11:'off'})

    def test_observe_new_positions_and_next_real_changes(self):
        def slot(i):
            import hashlib
            h=hashlib.sha256(str(i).encode()).hexdigest()
            return dict(i=i,etag=str(i),hash=h,phash=int(h[:12],16))
        rows=[slot(i) for i in range(1,16)]
        def start(count):
            self.c.execute("INSERT INTO photo_snaps(nm_id,source,slots,sig) VALUES(11,'own',%s,'old')",(json.dumps(rows[:count]),))
        def capture(data):
            def req(url,method='GET'):
                idx=int(url.split('/')[-1].split('.')[0])-1
                if idx>=len(data): raise HTTPError(url,404,'end',{},None)
                return MagicMock(__enter__=Mock(return_value=SimpleNamespace(headers={'ETag':data[idx]['etag']},read=lambda n:str(idx).encode())))
            with patch.object(photos,'_basket_url',return_value='https://example.test/1.webp'),patch.object(photos,'_req',side_effect=req), \
                 patch.object(photos,'_store',side_effect=lambda c,b:data[int(b)]):
                return photos._snapshot(self.c,11,'own')
        start(7)
        self.assertFalse(capture(rows)['event']['summary'])
        self.assertTrue(self.c.execute('SELECT coverage_parent FROM photo_snaps ORDER BY id DESC LIMIT 1').fetchone()['coverage_parent'])
        moved=rows.copy(); moved[7],moved[14]=moved[14],moved[7]
        self.assertIn('8 ↔ 15',capture(moved)['event']['summary'])
        self.assertIn(15,capture(moved[:14])['event']['removed'])
        self.c.raw('TRUNCATE photo_snaps')
        start(7)
        changed=rows.copy(); changed[2]=slot(30)
        self.assertEqual(capture(changed)['event']['replaced'],[3])
        self.assertNotIn(8,capture(rows)['event']['added'])
        self.c.raw('TRUNCATE photo_snaps')
        start(3)
        self.assertEqual(capture(rows[:5])['event']['added'],[4,5])

    def test_direct_animation_prepares_first_slide_and_only_renders_after_confirmation(self):
        cover = self.root/'wb.png'
        Image.new('RGB',(90,120),'red').save(cover)
        raw = self.root/'provider.mp4'
        media.ffmpeg('-f','lavfi','-i','color=c=blue:size=90x120:rate=25','-t','5','-c:v','libx264',raw)
        client = Mock(connection_id='fixture-grant')
        quoted, submitted = [], []
        def provider(method, **args):
            if method=='estimate_video_cost':
                conf = args['params']
                self.assertEqual(conf['medias'],[{'role':'start_image','value':'fixture-frame'}])
                self.assertIn('Свет на товаре',conf['prompt'])
                quoted.append(conf)
                return {'cost':{'credits_exact':6.25}}
            self.assertEqual(method,'generate_video_batch')
            submitted.append(args['requests'][0]['params'])
            return {'jobs':[{'index':0,'job_id':'test-job'}]}
        client.call.side_effect = provider
        user = {'id':1}
        options = dict(target=2,model='kling3_0',cover_seconds=5)
        with (patch.object(api.auth,'shop_role',return_value='editor'), patch.object(api,'audit'),
              patch.object(v,'kick'),patch.object(v,'directory',return_value=self.root),
              patch.object(v.db,'connect',return_value=nullcontext(self.c)),
              patch.object(v,'access',return_value='test'),patch.object(v.assistant,'access',return_value={'ok':True}),
              patch.object(v,'cover_file',return_value=1) as first,
              patch.object(v.visual,'file_path',return_value={'path':str(cover)}),
              patch.object(v.visual_ai,'_head',return_value='Товар'),
              patch.object(v.visual_ai,'_ask',return_value={'analysis':'Бутылка','brief':'Свет на товаре'}) as ai,
              patch.object(v.hf,'Client',return_value=client),patch.object(v.hf,'connected',return_value=True),
              patch.object(v.hf,'upload',return_value='fixture-frame') as upload,
              patch.object(v.hf,'wait',return_value={'status':'completed','result_url':'https://fixture.invalid/clip'}),
              patch.object(media,'fetch',side_effect=lambda url,target,limit:target.write_bytes(raw.read_bytes()))):
            api.prepare(1,1,api.Prepare(revision=0,**options),user,self.c)
            client.call.assert_not_called()
            v.worker(1,1)
            ready = api.state(1,1,user,self.c)
            self.assertEqual((ready['state'],ready['target'],ready['quoted_credits']),('quoted',2,6.25))
            self.assertEqual((ready['source_file'],ready['analysis'],ready['brief']),(1,'Бутылка','Свет на товаре'))
            self.assertEqual(ai.call_args.args[-1],[str(cover)])
            v.worker(1,1)
            self.assertEqual((len(quoted),len(submitted)),(1,0))
            with self.assertRaises(HTTPException):
                api.start(1,1,api.Start(revision=ready['revision'],credit_limit=6,**options),user,self.c)
            confirmed = api.Start(revision=ready['revision'],credit_limit=6.25,**options)
            api.start(1,1,confirmed,user,self.c)
            with self.assertRaises(HTTPException):
                api.start(1,1,confirmed,user,self.c)
            v.worker(1,1)
            v.worker(1,1)
            done = v.get(self.c,1)
            self.assertEqual(done['state'],'done',done['problem'])
            self.assertEqual(quoted,[submitted[0],submitted[0]])
            self.assertEqual(len(submitted),1)
            first.assert_called_once()
            ai.assert_called_once()
            upload.assert_called_once()
            media.verify(self.root/done['clips']['0']['file'],5)

    def test_restricted_sources_apply_to_saved_cover_and_scene_references(self):
        self.c.raw("""INSERT INTO vis_files(id,account_id,project_id,kind,name,sha,origin)
                      VALUES(2,1,1,'source','uploaded','own','загрузка'),(3,1,1,'source','card','wb','WB');
                      UPDATE vis_projects SET source_mode='uploaded' WHERE id=1""")
        project=v.visual.project(self.c,1,1)
        self.assertEqual([r['id'] for r in v.visual.render_sources(self.c,1)],[2])
        row={'source_file':None,'scenes':[]}
        v.enforce_sources(self.c,1,project,row,2)
        with self.assertRaises(v.VisualError):
            v.enforce_sources(self.c,1,project,row,3)
        self.c.raw("UPDATE vis_projects SET source_mode='selected',source_ids=ARRAY[3] WHERE id=1")
        self.assertEqual([r['id'] for r in v.visual.render_sources(self.c,1)],[3])
        with patch.object(v.visual,'file_path',return_value={'sha':'own'}), self.assertRaises(v.VisualError):
            v.enforce_sources(self.c,1,v.visual.project(self.c,1,1),{'source_file':1,'scenes':[]},None)

    def test_explicit_direct_cover_import_charges_once_without_a_quote(self):
        user = {'id':1}
        client = Mock(connection_id='demo')
        client.call.return_value = {'jobs':[{'index':0,'job_id':'sample'}]}
        src = self.root/'input.png'
        Image.new('RGB',(90,120),'red').save(src)
        raw = self.root/'sample.mp4'
        media.ffmpeg('-f','lavfi','-i','color=c=blue:size=90x120:rate=25','-t','5','-c:v','libx264',raw)
        with (patch.object(api.auth,'shop_role',return_value='editor'),patch.object(api,'audit'),patch.object(v,'kick'),
              patch.object(v,'directory',return_value=self.root),patch.object(v,'cover_file',return_value=1),
              patch.object(v,'access',return_value='demo'),patch.object(v.assistant,'access',return_value={'ok':True}),
              patch.object(v.hf,'connected',return_value=True),patch.object(v.hf,'Client',return_value=client),
              patch.object(v.visual,'file_path',return_value={'path':str(src)}),patch.object(v.hf,'upload',return_value='sample'),
              patch.object(v.hf,'wait',return_value={'status':'completed','result_url':'sample'}),
              patch.object(media,'fetch',side_effect=lambda url,p,limit:p.write_bytes(raw.read_bytes())),
              patch.object(v,'cost',side_effect=AssertionError('Unexpected quote')),
              patch.object(v.visual_ai,'_ask',side_effect=AssertionError('Unexpected AI brief'))):
            api.import_brief(1,1,api.ImportBrief(revision=0,kind='cover',text='Лёгкое движение',cover_seconds=5),user,self.c)
            opts=api.Prepare(revision=1,target=2,model='kling3_0',cover_seconds=5)
            api.direct(1,1,opts,user,self.c)
            with self.assertRaises(HTTPException):
                api.direct(1,1,opts,user,self.c)
            v.process(self.c,1,1)
            v.process(self.c,1,1)
            client.call.assert_called_once()
            done=v.get(self.c,1)
            self.assertIn('Лёгкое движение',client.call.call_args.kwargs['requests'][0]['params']['prompt'])
            media.verify(self.root/done['clips']['0']['file'],5)
            self.assertEqual(sum(v.scene_times(3,26))+3,26)
            with self.assertRaises(v.VisualError):
                v.scene_times(3,30)

    def test_direct_quote_refusal_preserves_draft_for_retry_and_blocks_payment(self):
        opts = dict(model='kling3_0',cover_seconds=5,target=2)
        provider = Mock()
        provider.call.side_effect = v.hf.HFServiceError('Отказ при расчёте')
        with (patch.object(api,'project',return_value={'id':1,'source_mode':'legacy'}),patch.object(api,'audit'),patch.object(v,'kick'),
              patch.object(v.db,'connect',return_value=nullcontext(self.c)),
              patch.object(v,'directory',return_value=self.root),patch.object(v,'cover_file',return_value=1),
              patch.object(v,'access',return_value='test'),patch.object(v.assistant,'access',return_value={'ok':True}),
              patch.object(v.visual,'file_path',return_value={'path':'fixture.png'}),
              patch.object(v.visual_ai,'_head',return_value='Товар'),
              patch.object(v.visual_ai,'_ask',return_value={'analysis':'Описание','brief':'Черновик'}) as ai,
              patch.object(v,'clip_params',return_value=v.params('kling3_0',5)),
              patch.object(v.hf,'Client',return_value=provider)):
            api.prepare(1,1,api.Prepare(revision=0,**opts),{'id':1},self.c)
            v.worker(1,1)
            r = v.get(self.c,1)
            self.assertEqual((r['state'],r['source_file'],r['brief'],r['problem']),('error',1,'Черновик','Отказ при расчёте'))
            provider.call.side_effect = None
            provider.call.return_value = {'cost':{'credits_exact':6.25}}
            price = api.estimate(1,1,api.Estimate(revision=r['revision'],with_cover=True,**opts),{'id':1},self.c)
            self.assertEqual(price['credits'],Decimal('6.25'))
            ai.assert_called_once()
            self.assertEqual([a.args[0] for a in provider.call.call_args_list],['estimate_video_cost']*2)

    def test_old_client_with_a_limit_prepares_before_pricing_and_honors_cap(self):
        with (patch.object(v.assistant,'access',return_value={'ok':True}),patch.object(v,'access',return_value='test'),
              patch.object(v,'directory',return_value=self.root),patch.object(v,'cover_file',return_value=1),
              patch.object(v.visual,'file_path',return_value={'path':'test.png'}),patch.object(v.visual_ai,'_head',return_value='Товар'),
              patch.object(v.visual_ai,'_ask',return_value={'analysis':'Описание','brief':'Готовое ТЗ'}),
              patch.object(v,'amounts',return_value=Decimal('7')) as price,patch.object(v,'render_clip') as render):
            v.enqueue(self.c,1,1,1,0,'kling3_0',5,2,6.25)
            price.assert_not_called()
            with self.assertRaisesRegex(v.VisualError,'выше подтверждённого лимита'):
                v.process(self.c,1,1)
            self.assertEqual(price.call_args.args[2]['brief'],'Готовое ТЗ')
            self.assertEqual(price.call_args.kwargs,{'with_cover':True,'total':None})
            render.assert_not_called()

    def test_all_four_targets_and_edits(self):
        c=self.c
        cover=self.root/'cover.png'
        Image.new('RGB',(90,120),'red').save(cover)
        raw=self.root/'blue.mp4'
        media.ffmpeg('-f','lavfi','-i','color=c=blue:size=90x120:rate=25','-t','5','-c:v','libx264',raw)
        c.execute('INSERT INTO vis_video_projects(project_id,source_file) VALUES(1,1)')
        client=Mock(connection_id='grant-a'); calls=[]
        scenes=[dict(**{k:f'{k} {i}' for k in v.SCENE_FIELDS},seconds=5,start='cut' if i%2 else 'continue') for i in range(5)]
        def call(method,**kw):
            if method=='estimate_video_cost': return {'cost':{'credits_exact':2.5,'credits':2}}
            self.assertEqual(method,'generate_video_batch'); conf=kw['requests'][0]['params']
            self.assertEqual(conf['medias'][0]['role'],'start_image')
            calls.append(conf);return {'jobs':[{'index':0,'job_id':str(len(calls))}]}
        client.call.side_effect=call
        with ExitStack() as stack:
            for mod,attr,kw in [
                (v,'directory',{'return_value':self.root}),(v,'access',{'return_value':'mock'}),
                (v.assistant,'access',{'return_value':{'ok':True}}),(v.visual,'file_path',{'return_value':{'path':str(cover)}}),
                (v.visual,'files',{'return_value':[]}),(v.visual_ai,'_head',{'return_value':'Test product'}),
                (v.visual_ai,'_ask',{'side_effect':[{'analysis':'Предмет','brief':'Стартовый кадр'},{'goals':[f'Цель {i}' for i in range(5)]},{'scenes':scenes}]}),
                (v.hf,'Client',{'return_value':client}),(v.hf,'upload',{'return_value':'media'}),
                (v.hf,'wait',{'return_value':{'status':'completed','result_url':'https://fixture.invalid/clip'}}),
                (media,'fetch',{'side_effect':lambda url,target,limit:target.write_bytes(raw.read_bytes())})]:
                stack.enter_context(patch.object(mod,attr,**kw))
            for target in (1,2,3,4):
                r=v.get(c,1)
                cap=v.amounts(c,1,r,'kling3_0',5,target)
                self.assertEqual(cap,[0,2.5,0,12.5][target-1])
                if target==3:
                    with patch.object(v.hf,'Client',side_effect=AssertionError('paid path')), patch.object(api,'audit'), patch.object(v,'kick'), patch.object(api.auth,'shop_role',return_value='editor'):
                        api.script(1,1,api.Revision(revision=r['revision']),{'id':1},c)
                        v.process(c,1,1)
                    self.assertEqual(len(v.get(c,1)['funnel']),5)
                else:
                    v.enqueue(c,1,1,1,r['revision'],'kling3_0',5,target,float(cap))
                with self.assertRaises(v.VisualError): v.enqueue(c,1,1,1,r['revision'],'kling3_0',5,target,float(cap))
                v.process(c,1,1)
                if target==1:
                    r=v.get(c,1);v.edit(c,1,1,r['revision'],'Правка менеджера',[])
                elif target==3:
                    r=v.get(c,1); r['scenes'][2]['action']='Особый кадр'
                    v.edit(c,1,1,r['revision'],r['brief'],r['scenes'])
            self.assertEqual(len(calls),6);self.assertIn('Правка менеджера',calls[0]['prompt'])
            self.assertIn('Особый кадр',calls[3]['prompt'])
            r=v.get(c,1);final=self.root/r['final_file'];media.verify(final,30)
            media.verify(self.root/r['main_file'],25)
            with patch.object(api,'audit'),patch.object(api.auth,'shop_role',return_value='editor'):
                for kind in ('cover','main','final','cover'):
                    api.save_to_library(1,1,kind,api.Revision(revision=r['revision']),{'id':1},c)
                saved=api.library(1,{'id':1},c)['rows']
                self.assertCountEqual([x['kind'] for x in saved],['cover','main','final'])
                with self.assertRaises(HTTPException):
                    api.saved_media(2,saved[0]['id'],False,{'id':1},c)
            frame=self.root/'first.png';media.ffmpeg('-i',final,'-frames:v',1,frame)
            red,green,blue=Image.open(frame).convert('RGB').getpixel((360,640))
            self.assertGreater(red,240);self.assertLess(blue,10)
            self.assertEqual(v.amounts(c,1,r,'kling3_0',5,4),0)
            r['scenes'][3]['action']='Другая камера'
            v.edit(c,1,1,r['revision'],r['brief'],r['scenes'])
            self.assertEqual(set(v.get(c,1)['clips']),{'0','1','2','3'})
            self.assertIsNone(v.get(c,1)['main_file'])
            edited=v.get(c,1)
            cap=v.amounts(c,1,edited,'kling3_0',5,4)
            self.assertEqual(cap,5)
            v.enqueue(c,1,1,1,edited['revision'],'kling3_0',5,4,float(cap))
            v.process(c,1,1)
            revised=v.get(c,1)
            self.assertNotEqual(r['final_file'],revised['final_file'])
            with patch.object(api,'audit'),patch.object(api.auth,'shop_role',return_value='editor'):
                api.save_to_library(1,1,'final',api.Revision(revision=revised['revision']),{'id':1},c)
                versions=[item for item in api.library(1,{'id':1},c)['rows'] if item['kind']=='final']
                self.assertEqual({item['revision'] for item in versions},{r['revision'],revised['revision']})
            with patch.object(api.auth,'shop_role',return_value='viewer'):
                for item in saved:
                    self.assertTrue(api.saved_media(1,item['id'],True,{'id':1},c).path.is_file())

    def test_ambiguous_submission_cannot_be_repeated_or_edited_away(self):
        self.c.execute("""INSERT INTO vis_video_projects(project_id,brief,clips,reserved)
                          VALUES(1,'ТЗ','{"0":{"phase":"submitting"}}',2.5)""")
        with patch.object(v.assistant,'access',return_value={'ok':True}),patch.object(v.hf,'Client') as hf:
            with self.assertRaisesRegex(v.VisualError,'не подтвердил'):
                v.enqueue(self.c,1,1,1,0,'kling3_0',5,2,100)
            with self.assertRaises(v.VisualError):v.edit(self.c,1,1,0,'Новое ТЗ',[])
            hf.assert_not_called()
        with patch.object(api.auth,'shop_role',return_value='viewer'):
            with self.assertRaises(HTTPException):api.project(self.c,{'id':1},1,1,True)
            with self.assertRaises(HTTPException):api.media(2,1,'final',False,{'id':1},self.c)
