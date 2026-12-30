"""One browser confirmation for one immutable shop/SKU/price recommendation."""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import json
from uuid import uuid4

from . import actions, cards, exclusions, repricer, repricer_prices
from .jam_scope import IN_WORK

Denied = actions.ActionDenied


def policy(c, shop, uid):
    row = c.execute("""SELECT b.updated_at FROM accounts a
        JOIN memberships m ON m.workspace_id=a.workspace_id JOIN users u ON u.id=m.user_id
        JOIN action_blocks b ON b.account_id=a.id AND b.block='prices'
        WHERE a.id=%s AND u.id=%s AND u.is_active AND a.is_active AND a.marketplace='wb'
        AND (m.shop_ids IS NULL OR a.id=ANY(m.shop_ids)) AND m.role IN ('owner','admin','editor')
        AND NOT a.actions_paused AND b.enabled AND coalesce(b.settings->>'price_mode','confirm')='confirm'
        FOR SHARE OF a,m,u,b""",(shop,uid)).fetchone()
    if not row:
        raise Denied("Для отправки нужны право редактора и включённый режим с подтверждением")
    if why := actions.can_write(c,shop,'prices'):
        raise Denied(why)
    return row['updated_at']


def quote(c,shop,qid,uid=None):
    q=c.execute("""SELECT q.*,i.settings,p.settings campaign FROM repricer_quotes q
        JOIN repricer_items i ON i.account_id=q.account_id AND i.nm_id=q.nm_id AND i.quote_id=q.id
        JOIN repricer_campaigns p ON p.account_id=q.account_id AND p.revision=q.revision
        WHERE q.account_id=%s AND q.id=%s FOR SHARE OF p,i""",(shop,qid)).fetchone()
    now=datetime.now(repricer.MSK)
    if not q and uid is not None:
        manual=c.execute("""SELECT q.* FROM repricer_quotes q JOIN nomenclature n
            ON n.account_id=q.account_id AND n.nm_id=q.nm_id
            WHERE q.account_id=%s AND q.id=%s AND q.revision=0 AND q.details->>'origin'='online_price'
            AND q.details->>'actor'=%s AND q.created_at>clock_timestamp()-interval '5 minutes'
            AND """+IN_WORK,(shop,qid,str(uid))).fetchone()
        if manual:
            return manual
    if not q or q['day']!=now.date() or not q['settings'].get('enabled',True) or q['settings'].get('control'):
        raise Denied("Рекомендация устарела или товар исключён")
    d=q['details']
    if (q['nm_id'] in exclusions.excluded(c,shop) or not d.get('new_base') or d.get('gaps')
            or not q['campaign']['start']<=now.date().isoformat()<=q['campaign']['end']
            or (d.get('slot') and d['slot']!=repricer.slot_key(now))
            or (d.get('next_check') and datetime.fromisoformat(d['next_check'])<=now)):
        raise Denied("Рекомендация сейчас недоступна. Обновите расчёт")
    return q


def verify_live(c,shop,q):
    d=q['details']
    if repricer_prices.live(c,shop,q['nm_id']) != (d['base'],d['discount'],d['seller']):
        raise Denied("WB не подтвердил прежнюю цену и скидку для всех размеров. Нужен новый расчёт")


def drop_checks(c,q):
    d=q['details']
    hist=c.execute("""SELECT max((q.details->>'seller')::numeric) price FROM repricer_submissions s
        JOIN repricer_quotes q ON q.id=s.quote_id WHERE s.account_id=%s AND s.nm_id=%s
        AND s.status<>'rejected' AND s.sent_at>now()-interval '24 hours'""",(q['account_id'],q['nm_id'])).fetchone()
    high=Decimal(str(max(d['seller'],cards._day_max_final(c,q['account_id'],q['nm_id']) or 0,float(hist['price'] or 0))))
    proposed=Decimal(str(d['new_seller']))
    return {'high':float(high),'ack':proposed<high*Decimal('0.85'),'type_price':proposed<high*Decimal('0.80')}


def manual_floor(c,shop,nm,details):
    """Apply strict limits to both the entered price and the amount WB can actually set."""
    row=c.execute("""SELECT cost FROM cost_price WHERE account_id=%s AND nm_id=%s
        AND valid_from<=%s ORDER BY valid_from DESC LIMIT 1 FOR SHARE""",
        (shop,nm,datetime.now(repricer.MSK).date())).fetchone()
    cost=Decimal(str(row['cost'])) if row and row['cost'] is not None else None
    final=min(Decimal(str(details['requested'])), Decimal(str(details['new_seller'])))
    old=Decimal(str(details['seller']))
    problems=[]
    if cost is None or not cost.is_finite() or cost<=0:
        problems.append('Нет подтверждённой себестоимости товара.')
    elif final<cost:
        problems.append(f'Цена ниже себестоимости {cost.normalize():f} ₽.')
    if final<old*Decimal('0.70'):
        problems.append(f'Снижение больше 30% от предыдущей цены {old.normalize():f} ₽.')
    if problems:
        raise Denied('Изменение заблокировано. '+' '.join(problems))


def manual_preview(c,shop,uid,nm,requested,base,discount):
    policy(c,shop,uid)
    if not c.execute('SELECT 1 FROM nomenclature n WHERE n.account_id=%s AND n.nm_id=%s AND '+IN_WORK,
                     (shop,nm)).fetchone():
        raise Denied('Артикул отсутствует в товарах магазина в работе.')
    live=repricer_prices.live(c,shop,nm)
    if live is None or live[:2]!=(base,discount):
        raise Denied('WB не подтвердил показанную цену и скидку для всех размеров. Обновите таблицу цен.')
    factor=(100-Decimal(discount))/100
    new_base=int((requested/factor).to_integral_value(rounding=ROUND_HALF_UP))
    if not 1<=new_base<=100_000_000:
        raise Denied('Новая базовая цена выходит за допустимые пределы.')
    details={'base':base,'discount':discount,'seller':live[2],'requested':str(requested),'new_base':new_base,
             'new_seller':float(new_base*factor),'origin':'online_price','actor':uid,'strategy':'manual',
             'action':'Ручное изменение цены','reason':'Расчётная цена из ОнлайнЦены'}
    stamp=policy(c,shop,uid)
    manual_floor(c,shop,nm,details)
    if new_base==base:
        raise Denied('После округления базовая цена остаётся прежней.')
    q=c.execute("""INSERT INTO repricer_quotes(account_id,nm_id,day,revision,digest,details)
        VALUES (%s,%s,%s,0,%s,%s) RETURNING *""",
        (shop,nm,datetime.now(repricer.MSK).date(),str(uuid4()),json.dumps(details))).fetchone()
    return approve(c,shop,uid,q,stamp)


def preview(c,shop,uid,qid):
    policy(c,shop,uid)
    q=quote(c,shop,qid,uid)
    verify_live(c,shop,q)
    stamp=policy(c,shop,uid)
    q=quote(c,shop,qid,uid)
    if q['details'].get('origin')=='online_price':
        manual_floor(c,shop,q['nm_id'],q['details'])
    return approve(c,shop,uid,q,stamp)


def approve(c,shop,uid,q,stamp):
    qid=q['id']
    pending=c.execute("""SELECT 1 FROM repricer_submissions WHERE account_id=%s AND
        (quote_id=%s OR (nm_id=%s AND status IN ('dispatching','sent','uncertain')))""",(shop,qid,q['nm_id'])).fetchone()
    if pending:
        raise Denied("По этому предложению или товару уже есть заявка. Сверьте её с WB")
    nonce=uuid4()
    c.execute("DELETE FROM repricer_approvals WHERE user_id=%s AND expires_at<now()",(uid,))
    c.execute("""INSERT INTO repricer_approvals(nonce,quote_id,user_id,settings_at,expires_at)
        VALUES (%s,%s,%s,%s,now()+interval '5 minutes')""",(nonce,qid,uid,stamp))
    checks=drop_checks(c,q)
    c.commit()
    return {'nonce':str(nonce),'quote':qid,'nm':q['nm_id'],**q['details'],**checks}


def payload(q):
    d=q['details']
    return {'data':[{'nmID':q['nm_id'],'price':d['new_base'],'discount':d['discount']}]}


def consume_dispatch(c,shop,uid,consent,body):
    """Called after the WB limiter. Commit a unique claim before the external call."""
    verify_live(c,shop,quote(c,shop,consent.quote,uid))
    stamp=policy(c,shop,uid)
    q=quote(c,shop,consent.quote,uid)
    d=q['details']
    if (not consent.confirmed or consent.nm!=q['nm_id'] or consent.base!=d['base']
            or consent.new_base!=d['new_base'] or consent.discount!=d['discount'] or body!=payload(q)):
        raise Denied("Подтверждение не совпадает с товаром и ценой")
    if d.get('origin')=='online_price':
        manual_floor(c,shop,q['nm_id'],d)
    checks=drop_checks(c,q)
    if (checks['ack'] and not consent.ack) or (checks['type_price'] and consent.typed_price!=Decimal(str(d['new_seller']))):
        raise Denied("Подтвердите снижение за сутки и итоговую сумму")
    nonce=c.execute("""DELETE FROM repricer_approvals WHERE nonce=%s AND user_id=%s AND quote_id=%s
        AND settings_at=%s AND expires_at>clock_timestamp() RETURNING nonce""",(consent.nonce,uid,q['id'],stamp)).fetchone()
    if not nonce:
        raise Denied("Подтверждение истекло, уже использовано или настройки изменились")
    row=c.execute("""INSERT INTO repricer_submissions(quote_id,account_id,nm_id,user_id,status,dispatch_nonce)
        VALUES (%s,%s,%s,%s,'dispatching',%s) ON CONFLICT DO NOTHING RETURNING quote_id""",
        (q['id'],shop,q['nm_id'],uid,consent.nonce)).fetchone()
    if not row:
        raise Denied("Заявка уже зарегистрирована")
    c.commit()
                                                                            
    try:
        if policy(c,shop,uid)!=stamp:
            raise Denied("Настройки изменились")
        quote(c,shop,consent.quote,uid)
        if d.get('origin')=='online_price':
            manual_floor(c,shop,q['nm_id'],d)
    except Denied:
        c.execute("UPDATE repricer_submissions SET status='rejected' WHERE dispatch_nonce=%s",(consent.nonce,))
        c.commit()
        raise


def submit(c,shop,uid,consent):
    policy(c,shop,uid)
    q=quote(c,shop,consent.quote,uid)
    result=actions.wb_write(c,shop,'prices','POST','prices','/api/v2/upload/task',payload(q),
        uid=uid,target=str(q['nm_id']),before={'price':q['details']['base'],'discount':q['details']['discount']},
        repricer_quote=consent)
    return {'status':'sent','wb_id':result['data']['id']}


def reconcile(c,shop,qid):
    row=c.execute("""SELECT s.*,q.details FROM repricer_submissions s JOIN repricer_quotes q ON q.id=s.quote_id
        WHERE s.account_id=%s AND s.quote_id=%s""",(shop,qid)).fetchone()
    if not row or row['status'] in ('applied','rejected'):
        return {'status':row['status'] if row else None,'wb_id':row['wb_id'] if row else None}
    if not row['wb_id']:
        seen=repricer_prices.live(c,shop,row['nm_id'])
        return {'status':row['status'],'wb_id':None,'observed':seen[2] if seen else None}
    data=repricer_prices.read(c,shop,'/api/v2/history/goods/task',{'uploadID':row['wb_id'],'limit':1000,'offset':0})
    goods=[g for g in data.get('historyGoods') or [] if g.get('nmID')==row['nm_id']]
    status=row['status']; d=row['details']
    if data.get('uploadID')!=row['wb_id']:
        raise Denied('WB вернул данные другой заявки')
    if goods and all(g.get('status')==3 for g in goods):
        status='rejected'
    elif goods and all(g.get('status')==2 and not g.get('errorText') and g.get('price')==d['new_base']
            and g.get('discount')==d['discount'] for g in goods):
        if repricer_prices.live(c,shop,row['nm_id'])==(d['new_base'],d['discount'],d['new_seller']):
            status='applied'
    c.execute("""UPDATE repricer_submissions SET status=%s,checked_at=now() WHERE quote_id=%s
        AND status NOT IN ('applied','rejected')""",(status,qid))
    c.commit()
    return {'status':status,'wb_id':row['wb_id']}
