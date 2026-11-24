"""Private WB recommendation ledger. Calculations have no path to a price upload."""
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import exclusions, repricer_data as source, repricer_engine as engine, repricer_slots as slots

MSK=ZoneInfo('Europe/Moscow')
MOVES={'up','back','follow','down'}
LABELS={'growth':'Постепенное повышение','profit':'Целевая прибыль','orders':'План заказов'}


def dump(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,default=str)


def slot_key(now):
    measure=slots.measurement(now)
    return f'{now.date()}/{measure[0]}/{measure[1]}' if measure else f'{now.date()}/ожидание'


def catalog(c, shop):
    out=exclusions.excluded(c,shop)
    return [r for r in c.execute("""SELECT nm_id,vendor_code,title,subject FROM nomenclature
           WHERE account_id=%s ORDER BY vendor_code,nm_id""",(shop,)) if r['nm_id'] not in out]


def defaults(day):
    return {'start':day.isoformat(),'end':(day+timedelta(days=30)).isoformat(),'target':10.0,'margin':18.0,
            'floor_pct':15.0,'over_days':120,'loco_share':2.0,'loco_margin':8.0,'follow':False,'season':[],'bands':[],
            'curve_min':100,'drr_max':5.0,'keep_promo':True}


def invalidate(c,shop):
    c.execute("""UPDATE repricer_campaigns SET revision=revision+1,calculated_slot=NULL
            WHERE account_id=%s""",(shop,))


def save_campaign(c,shop,settings):
    c.execute("""INSERT INTO repricer_campaigns(account_id,settings) VALUES (%s,%s)
        ON CONFLICT(account_id) DO UPDATE SET settings=excluded.settings,revision=repricer_campaigns.revision+1,
        calculated_slot=NULL""",(shop,dump(settings)))


def save_item(c,shop,nm,spec):
    c.execute("SELECT revision FROM repricer_campaigns WHERE account_id=%s FOR UPDATE",(shop,))
    c.execute("""INSERT INTO repricer_items(account_id,nm_id,settings) VALUES (%s,%s,%s)
       ON CONFLICT(account_id,nm_id) DO UPDATE SET settings=excluded.settings,quote_id=NULL""",(shop,nm,dump(spec)))
    invalidate(c,shop)


def board(c,shop):
    products=catalog(c,shop)
    allowed={r['nm_id'] for r in products}
    config=c.execute('SELECT settings,calculated_at,revision FROM repricer_campaigns WHERE account_id=%s',(shop,)).fetchone()
    rows=[r for r in c.execute("""SELECT i.nm_id,i.settings,q.id,q.day,q.details,s.status,s.wb_id,
        q.revision=(SELECT revision FROM repricer_campaigns WHERE account_id=i.account_id) AS current
        FROM repricer_items i LEFT JOIN repricer_quotes q ON q.id=i.quote_id
        LEFT JOIN repricer_submissions s ON s.quote_id=q.id WHERE i.account_id=%s ORDER BY i.nm_id""",(shop,)) if r['nm_id'] in allowed]
    return {'campaign':config,'defaults':defaults(datetime.now(MSK).date()),'products':products,'rows':rows}


def history(c,shop,nm):
    quotes=c.execute("""SELECT q.id,q.created_at,q.details->>'strategy' strategy,q.details->>'action' action,
        q.details->>'reason' reason,q.details->>'seller' seller,q.details->>'new_seller' new_seller,
        s.status,s.wb_id FROM repricer_quotes q LEFT JOIN repricer_submissions s ON s.quote_id=q.id
        WHERE q.account_id=%s AND q.nm_id=%s ORDER BY q.id DESC LIMIT 100""",(shop,nm)).fetchall()
    marks=c.execute("""SELECT mark,note,until_day,own_price,created_at FROM repricer_marks
        WHERE account_id=%s AND nm_id=%s ORDER BY id DESC LIMIT 100""",(shop,nm)).fetchall()
    visibility=c.execute("""SELECT er.d_from AS day,sum(e.views) views,sum(e.clicks) clicks,sum(e.orders) orders
        FROM entry_rows e JOIN entry_reports er ON er.id=e.report_id WHERE er.account_id=%s AND e.nm_id=%s
        AND er.d_from=er.d_to AND er.d_to>=current_date-30 GROUP BY er.d_from ORDER BY er.d_from DESC""",(shop,nm)).fetchall()
    heat=c.execute("""SELECT order_dt::date AS day, extract(hour FROM order_dt)::int/2 slot,count(*) qty
        FROM orders WHERE account_id=%s AND nm_id=%s AND order_dt>=(now() AT TIME ZONE 'Europe/Moscow')::date-30
        AND order_dt<(now() AT TIME ZONE 'Europe/Moscow')::date GROUP BY 1,2 ORDER BY 1 DESC,2""",(shop,nm)).fetchall()
    return {'quotes':quotes,'marks':marks,'visibility':visibility,'heat':heat}


def order_plan(c,shop,items,now,cfg):
    measured=slots.measurement(now)
    if not measured: return {}
    day,last=measured
    ids=[i['nm_id'] for i in items if i['settings']['strategy']=='orders']
    if not ids: return {}
    counts=defaultdict(lambda:[0]*12)
    past=defaultdict(lambda:[0]*12)
    shop_curve=[0]*12
    series=c.execute("""SELECT order_dt::date d,CASE WHEN nm_id=ANY(%s) THEN nm_id ELSE 0 END nm,
        extract(hour from order_dt)::int/2 slot,count(*) n
        FROM orders WHERE account_id=%s AND order_dt>=%s AND order_dt<%s GROUP BY 1,2,3 ORDER BY 1 DESC""",
        (ids,shop,day-timedelta(days=30),day+timedelta(days=1)))
    for r in series:
        dt,nm,slot,n=r['d'],r['nm'],r['slot'],r['n']
        if dt==day: counts[nm][slot]+=n
        else:
            past[nm][slot]+=n
            shop_curve[slot]+=n
    if sum(shop_curve)<cfg['curve_min']:
        previous_day=None
        for r in c.execute("""SELECT order_dt::date d, extract(hour FROM order_dt)::int/2 slot, count(*) n
            FROM orders WHERE account_id=%s AND order_dt>=%s AND order_dt<%s
            GROUP BY 1,2 ORDER BY 1 DESC""",(shop,day-timedelta(days=400),day-timedelta(days=30))):
            if previous_day!=r['d'] and sum(shop_curve)>=cfg['curve_min']:
                break
            shop_curve[r['slot']]+=r['n']
            previous_day=r['d']
    anchors={r['nm_id']:float(r['seller_price']) for r in c.execute("""SELECT nm_id,seller_price
        FROM repricer_anchors WHERE account_id=%s AND day=%s""",(shop,day-timedelta(days=1)))}
    result={}
    for i in items:
        nm,spec=i['nm_id'],i['settings']
        if spec['strategy']!='orders': continue
        qty=past[nm]; own=sum(qty)>=cfg['curve_min']
        curve=qty if own else shop_curve
        shares=[v/sum(curve) for v in curve] if sum(curve) else []
        actual=sum(counts[nm][:last+1]); base=anchors.get(nm)
        expected=slots.due_plan(spec['per_day'],shares,last)[1] if shares else None
        fill=actual/expected*100 if expected else None
        price=slots.quote_price(base,fill,slots.bands_of(cfg),spec.get('min_price'))[0] if base and fill is not None else None
        result[nm]={'slots':counts[nm], 'shares':shares,'curve':'товар' if own else 'магазин','last':last,'day':day.isoformat(),
                    'forecast':round(actual/sum(shares[:last+1]),1) if shares and sum(shares[:last+1]) else None,
                    'actual':actual,'expected':round(expected,2) if expected is not None else None,'base':base,
                    'fill':round(fill,1) if fill is not None else None,'price':price}
    return result


def capture_anchors(ctx,now):
    if now.hour!=23 or now.minute<50: return
    shop=ctx.acc['id']
    ids=[r['nm_id'] for r in ctx.c.execute("""SELECT nm_id FROM repricer_items i WHERE account_id=%s
        AND settings->>'strategy'='orders' AND coalesce((settings->>'enabled')::boolean,true) AND NOT EXISTS (SELECT 1 FROM repricer_anchors a
        WHERE a.account_id=i.account_id AND a.nm_id=i.nm_id AND a.day=%s)""",(shop,now.date()))]
    ids=list(set(ids)-exclusions.excluded(ctx.c,shop))
    if not ids: return
    from .repricer_prices import price_from_good
    for start in range(0,len(ids),1000):
        batch=ids[start:start+1000]
        data=ctx.wb.call('prices','/api/v2/list/goods/filter','POST',body={'nmList':batch},archive_response=False)
        seen=datetime.now(MSK)
        if seen.date()!=now.date() or seen.hour!=23: return
        for g in (data or {}).get('data',{}).get('listGoods',[]):
            price=price_from_good(g)
            if price and g.get('nmID') in batch:
                ctx.c.execute("""INSERT INTO repricer_anchors VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT DO NOTHING""",(shop,g['nmID'],now.date(),seen,price[2]))
        ctx.c.commit()


def refresh(c,shop,*,force=False,now=None):
    now=now or datetime.now(MSK); day=now.date(); key=slot_key(now)
    camp=c.execute('SELECT * FROM repricer_campaigns WHERE account_id=%s FOR UPDATE',(shop,)).fetchone()
    if not camp or (not force and camp['calculated_slot']==key): return
    cfg=camp['settings']
    items=c.execute("""SELECT i.nm_id,i.settings,n.vendor_code,n.title,n.data ? 'photos' has_photos,
        jsonb_array_length(CASE WHEN jsonb_typeof(n.data->'photos')='array' THEN n.data->'photos' ELSE '[]' END) photos
        FROM repricer_items i JOIN nomenclature n USING(account_id,nm_id) WHERE i.account_id=%s""",(shop,)).fetchall()
    excluded=exclusions.excluded(c,shop)
    items=[i for i in items if i['nm_id'] not in excluded and i['settings'].get('enabled',True)]
    ids=[i['nm_id'] for i in items]
    if ids:
        calculate(c,shop,camp,items,ids,now)
    c.execute("UPDATE repricer_campaigns SET calculated_at=now(),calculated_slot=%s WHERE account_id=%s",(key,shop))


def calculate(c,shop,camp,items,ids,now):
    cfg=camp['settings']; day=now.date()
    names=[i['vendor_code'] for i in items]
    from collections import Counter
    unique=Counter(names)
    name={i['nm_id']:i['vendor_code'] if i['vendor_code'] and unique[i['vendor_code']]==1 else f"WB {i['nm_id']}" for i in items}
    art=source.orders(c,shop,ids,day)
    hist,prices=source.price_history(c,shop,ids,day)
    stock=source.warehouse(c,shop,ids)
    caps=source.promotions(c,shop,ids,day)
    if cfg.get('upload_id') and cfg.get('promo_until','')>=day.isoformat():
        uploaded=c.execute('SELECT name,items FROM promo_uploads WHERE id=%s AND account_id=%s',(cfg['upload_id'],shop)).fetchone()
        for v in (uploaded or {}).get('items',[]):
            nm=int(v['nm_id']); limit=v.get('price')
            if limit and limit>0 and (nm not in caps or limit>caps[nm]['cap']):
                caps[nm]={'cap':float(limit),'promo':uploaded['name'],'end':cfg['promo_until']}
    ads,shares,store=source.advertising(c,shop,ids,day)
    finance=source.finances(c,shop,ids,day,ads) if any(i['settings']['strategy']=='profit' for i in items) else {}
    loco_ids=[i['nm_id'] for i in items if i['settings']['strategy']=='profit' and shares.get(i['nm_id'],0)>=cfg['loco_share']]
    cpo=source.campaign_cpo(c,shop,loco_ids,day) if loco_ids else {}
    marks={r['nm_id']:r for r in c.execute("""SELECT DISTINCT ON(nm_id) * FROM repricer_marks
       WHERE account_id=%s AND nm_id=ANY(%s) ORDER BY nm_id,id DESC""",(shop,ids))}
    clocks={r['collector']:r['last_ok_at'] for r in c.execute("""SELECT collector,last_ok_at FROM collector_state
        WHERE account_id=%s AND collector IN ('orders','ad_stats') AND last_error IS NULL""",(shop,))}
    fresh=lambda kind,h:bool(clocks.get(kind) and now-clocks[kind]<=timedelta(hours=h))
    slot_rows=order_plan(c,shop,items,now,cfg)
    decisions={}; aligns={}
    for strategy in ('growth','profit'):
        group=[i for i in items if i['settings']['strategy']==strategy]
        if not group: continue
        nmids=[i['nm_id'] for i in group]
        mapped=lambda d:{name[n]:v for n,v in d.items() if n in name and n in member_ids}
        member_ids=set(nmids)
        ctrls=[name[i['nm_id']] for i in group if i['settings'].get('control')]
        params={'rows':[{'a':name[i['nm_id']], 'anchor':i['settings'].get('anchor')} for i in group],
                'start':cfg['start'],'end':cfg['end'],'ctrl':ctrls,'floor_pct':cfg['floor_pct'],'target_pct':cfg['target'],
                'june_orders_day':max(1,sum(sum(art[n]['c'].values()) for n in nmids)/45),
                'cover_days':cfg['over_days'],'merge_glue':cfg.get('merge_glue',False),'follow_original':cfg['follow'],'loco_keep_promo':[name[n] for n in nmids] if cfg['keep_promo'] else []}
        if strategy=='profit':
            params['turnover']={'enabled':True,'days_source':'calc','zones':[{'max_days':None,'tgt':cfg['target']}],
                'no_raise_days':cfg['over_days'],'season':bool(cfg['season'])}
            params['op_target']={'enabled':True,'margin_days':7,'margin_min_rev':20000,'zones':[{'max_days':20,'op':cfg['margin']+4},
                {'max_days':3650,'op':cfg['margin']}],'loco_cpo':{'orders':30,'max_days':7,'min':180,'max':220},'loco_op':cfg['loco_margin'],'over_op':cfg['margin'],
                'low_op':cfg['margin'],'drr_max':cfg['drr_max'],'max_raise_pp':25,'step_max_pp':2.5,'down_step_pp':1,'down_every_days':2}
        availability={i['nm_id']:i['settings'] for i in group if i['settings'].get('stock_day')==day.isoformat()}
        source_price={n:round(prices[n]['seller']) for n in nmids if n in prices and prices[n]['usable'] and prices[n]['seller']}
        state=c.execute("""SELECT state FROM repricer_states WHERE account_id=%s AND strategy=%s AND day<%s AND day>=%s
            ORDER BY day DESC LIMIT 1""",(shop,strategy,day,cfg['start'])).fetchone()
        inputs={'cpo_daily':mapped(cpo),'finance':mapped(finance),'store':store,'ff':mapped({n:s['ff'] for n,s in availability.items() if s.get('ff') is not None}),
            'to_wb':mapped({n:s['inbound'] for n,s in availability.items() if s.get('inbound') is not None}),
            'photos':{name[i['nm_id']]:i['photos'] for i in group if i['has_photos']},
            'holds':mapped({n:{'until':m['until_day'].isoformat(),'why':m['note'],'from':m['created_at'].astimezone(MSK).date().isoformat()}
                         for n,m in marks.items() if m['mark']=='skip' and m['until_day']}),
            'discount':mapped({n:float(prices[n]['discount']) for n in source_price}),
            'season':{'coefs':dict(enumerate(cfg['season'],1))},
            'promos':{'cap':mapped(caps),'loco':mapped({n:{'share':v} for n,v in shares.items() if v>=cfg['loco_share']})}}
        result,new_state,align,_=engine.calculate(day,params,mapped(art),mapped(stock),mapped(source_price),
             {d:mapped(v) for d,v in hist.items()},state['state'] if state else {'arts':{},'meta':{}},inputs)
        decisions.update({r['nm']:r for r in result}); aligns.update({r['a']:r for r in align})
        c.execute("""INSERT INTO repricer_states VALUES (%s,%s,%s,%s) ON CONFLICT(account_id,strategy,day)
            DO UPDATE SET state=excluded.state""",(shop,strategy,day,dump(new_state)))
    for i in items:
        nm,s=i['nm_id'],i['settings']; strategy=s['strategy']; p=prices.get(nm) or {}
        r=decisions.get(nm,{})
        valid=bool(p.get('usable') and p.get('price') and p['snap_at']>=now-timedelta(hours=24) and 0<=p['discount']<100)
        base=int(p['price']) if valid else None; disc=int(p['discount']) if valid else None
        seller=float(p['seller']) if valid else None
        gaps=[]
        if not valid: gaps.append('Нет свежей единой рублёвой цены и скидки для всех размеров')
        if not fresh('orders',3): gaps.append('Заказы статистики WB давно не обновлялись')
        if not cfg['start']<=day.isoformat()<=cfg['end']: gaps.append('Сегодня вне периода кампании')
        kind,reason,price=r.get('kind','hold'),r.get('note') or '',r.get('new_price')
        plan=slot_rows.get(nm,{})
        if strategy=='orders':
            kind='hold'; price=plan.get('price')
            if not plan: gaps.append('Первый двухчасовой интервал ещё не закрыт')
            elif plan['day']!=day.isoformat(): gaps.append('Закрыт последний интервал вчерашнего дня. Следующий расчёт сегодня с 02:00 МСК')
            elif price is None: gaps.append('Нет замера цены в 23:50 МСК или истории для кривой заказов')
            else:
                reason=f"Заказов {plan['actual']}, план к концу интервала {plan['expected']:g}. База в 23:50 — {plan['base']:g} ₽."
                kind='up' if seller and price>seller else 'back' if seller and price<seller else 'hold'
        else:
            if not r: gaps.append('Нет заказов или истории цен для расчёта')
            if nm not in stock: gaps.append('Нет завершённого снимка доступных остатков WB за сутки')
            if stock.get(nm,0)<20 and (s.get('stock_day')!=day.isoformat() or s.get('ff') is None):
                gaps.append('Для малого остатка WB нужен остаток фулфилмента на сегодня')
            if not i['has_photos']: gaps.append('Неизвестно наличие фото')
            if not s.get('anchor'): gaps.append('Укажите базовую цену кампании')
            if strategy=='profit':
                if s.get('stock_day')!=day.isoformat() or s.get('ff') is None or s.get('inbound') is None:
                    gaps.append('Нужны остаток фулфилмента и товар в пути на сегодня')
                if r.get('op_goal') is None: gaps.append('Не подтверждена экономика 7 или 14 дней после налога')
                if nm in loco_ids and not cpo.get(nm): gaps.append('Нет детализации кампаний для оценки CPO локомотива')
                if not fresh('ad_stats',24): gaps.append('Реклама за период не подтверждена')
        if cfg.get('keep_promo') and shares.get(nm,0)>=cfg['loco_share'] and not caps.get(nm) and strategy!='orders':
            gaps.append('Не подтверждена проходная цена акции локомотива')
        if s.get('control'): kind='ctrl'; reason='Контрольный товар. Оставьте прежнюю цену.'
        mark=marks.get(nm)
        if mark and mark['mark']=='skip' and mark['until_day'] and day<mark['until_day']:
            kind='skip';reason=f"Отложено до {mark['until_day']}. {mark['note']}"
        if mark and mark['mark']=='done' and mark['created_at'].astimezone(MSK).date()==day:
            kind='done'; reason='Менеджер отметил выполнение вручную. '+mark['note']
        if mark and mark['mark']=='own' and mark['created_at'].astimezone(MSK).date()==day and kind not in ('ctrl','off','skip'):
            price=float(mark['own_price']); kind='up' if seller and price>seller else 'back'
            reason='Сумма предложена менеджером. '+mark['note']
        if price and s.get('min_price') and price<s['min_price']:
            price=max(price,min(seller,s['min_price'])) if seller else None
        new_base=round(price/(1-disc/100)) if valid and price and kind in MOVES and not gaps else None
        if new_base and s.get('min_price') and seller>=s['min_price']:
            from math import ceil
            new_base=max(new_base,ceil(s['min_price']*100/(100-disc)))
        if new_base and new_base>100_000_000:
            gaps.append('Цена превышает допустимую границу')
            new_base=None
        if new_base==base or not new_base or new_base<1: new_base=None
        detail={'strategy':strategy,'base':base,'discount':disc,'seller':seller,'new_base':new_base,
                'next_check':((now.replace(minute=0,second=0,microsecond=0)+timedelta(hours=2-now.hour%2)).isoformat()),
                'new_seller':round(new_base*(1-disc/100),2) if new_base else None,'action':('Проверить данные' if gaps else
                'Повысить' if new_base and new_base>base else 'Снизить' if new_base else 'Отмечено вручную' if kind=='done' else r.get('act','Держать') if kind not in ('ctrl','skip') else 'Оставить цену'),
                'reason':reason,'gaps':gaps,'orders':r.get('q',[]),'prices':r.get('p',[]),'stock':stock.get(nm),
                'promo':caps.get(nm),'ad_share':shares.get(nm),'turnover':r.get('turn'),'target_margin':r.get('op_goal'),
                'align':aligns.get(name[nm]),'plan':plan,'slot':slot_key(now) if strategy=='orders' else None}
        digest=hashlib.sha256(dump([day.isoformat(),camp['revision'],detail]).encode()).hexdigest()
        row=c.execute("""INSERT INTO repricer_quotes(account_id,nm_id,day,revision,digest,details) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT(account_id,nm_id,digest) DO UPDATE SET digest=excluded.digest RETURNING id""",
            (shop,nm,day,camp['revision'],digest,dump(detail))).fetchone()
        c.execute('UPDATE repricer_items SET quote_id=%s WHERE account_id=%s AND nm_id=%s',(row['id'],shop,nm))


def run(ctx):
    from importlib.util import find_spec
    if find_spec('stometric._repricer_rules') is None:
        return {'calculated': False, 'reason': 'rules_not_installed'}
    now=datetime.now(MSK)
    capture_anchors(ctx,now)
    refresh(ctx.c,ctx.acc['id'],now=now)
    return {'calculated':True}
