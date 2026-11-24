"""Read the selected WB shop. Campaign calculations never receive a write client."""
from collections import defaultdict
from datetime import timedelta

from .sheets import pnl_real


def price_history(c, shop, ids, today):
                                                                             
                                                                                
    history, current = defaultdict(dict), {}
    for r in c.execute("""WITH latest AS (
        SELECT DISTINCT ON (nm_id,(snap_at AT TIME ZONE 'Europe/Moscow')::date)
          nm_id,(snap_at AT TIME ZONE 'Europe/Moscow')::date AS day,snap_at
        FROM prices_snap WHERE account_id=%(shop)s AND nm_id=ANY(%(ids)s)
          AND snap_at >= (%(day)s::date-45)::timestamp AT TIME ZONE 'Europe/Moscow'
        ORDER BY nm_id,(snap_at AT TIME ZONE 'Europe/Moscow')::date,snap_at DESC)
        SELECT l.nm_id,l.day,l.snap_at,min(p.price) price,min(p.discount) discount,
          min(p.discounted_price) seller,
          bool_and(p.price IS NOT NULL AND p.discount IS NOT NULL AND p.discounted_price IS NOT NULL
            AND upper(coalesce(p.data->>'currencyIsoCode4217',''))='RUB')
          AND count(DISTINCT (p.price,p.discount,p.discounted_price))=1 usable
        FROM latest l JOIN prices_snap p ON p.account_id=%(shop)s AND p.nm_id=l.nm_id AND p.snap_at=l.snap_at
        GROUP BY l.nm_id,l.day,l.snap_at ORDER BY l.day""",dict(shop=shop,ids=ids,day=today)):
        if r['usable'] and r['seller'] and r['seller'] > 0:
            history[r['day'].isoformat()][r['nm_id']] = round(r['seller'])
        current[r['nm_id']] = r
    return history, current


def orders(c, shop, ids, today):
    articles = {nm:{'nm': {nm}, 'c':{}, 'p':{}} for nm in ids}
    for r in c.execute("""SELECT nm_id,order_dt::date AS day,count(*) qty,
                 mode() WITHIN GROUP(ORDER BY round(price_with_disc)) FILTER
                  (WHERE NOT is_cancel AND price_with_disc>0) price
        FROM orders WHERE account_id=%s AND nm_id=ANY(%s) AND order_dt>=%s AND order_dt<%s
        GROUP BY nm_id,order_dt::date""",(shop,ids,today-timedelta(days=45),today)):
        a = articles[r['nm_id']]
        a['c'][r['day'].isoformat()] = r['qty']
        if r['price']:
            a['p'][r['day'].isoformat()] = int(r['price'])
    return articles


def warehouse(c, shop, ids):
    return {r['nm_id']:int(r['quantity']) for r in c.execute("""SELECT nm_id,sum(quantity) quantity
        FROM stocks_wb_snap WHERE account_id=%s AND nm_id=ANY(%s)
        AND snap_at=(SELECT max(snap_at) FROM balance_stock_runs WHERE account_id=%s AND source='stocks_wb'
                     AND snap_at>now()-interval '24 hours')
        GROUP BY nm_id HAVING count(quantity)=count(*) AND min(quantity)>=0""",(shop,ids,shop))}


def promotions(c, shop, ids, today):
    caps = {}
    for r in c.execute("""SELECT DISTINCT ON (i.nm_id) i.nm_id,i.plan_price,p.name,
        (p.end_at AT TIME ZONE 'Europe/Moscow')::date until_day
        FROM wb_promo_items i JOIN wb_promotions p USING(account_id,promo_id)
        WHERE i.account_id=%s AND i.nm_id=ANY(%s) AND p.start_at<=now() AND p.end_at>=now()
        AND i.plan_price>0 AND i.updated_at>now()-interval '24 hours'
        ORDER BY i.nm_id,i.plan_price DESC""",(shop,ids)):
        caps[r['nm_id']] = {'cap':float(r['plan_price']), 'promo':r['name'] or 'Акция WB',
                              'end':r['until_day'].isoformat()}
                                                                             
                                                                                
    return caps


def advertising(c, shop, ids, today):
    ads, shares, store, spend = defaultdict(list), {}, {}, defaultdict(float)
    p=dict(s=shop, ids=ids, d=today)
    totals=c.execute("""SELECT sum((data->>'ads')::numeric) FILTER (WHERE day>=%(d)s::date-14) spend14,
        sum((data->>'ads')::numeric) FILTER(WHERE day>=%(d)s::date-7) spend7,
        sum((data->>'orders_sum')::numeric) FILTER(WHERE day>=%(d)s::date-7) sales7
        FROM agg_nm_day WHERE account_id=%(s)s AND day>=%(d)s::date-14 AND day<%(d)s""",p).fetchone()
    if totals['sales7'] and totals['spend7'] is not None:
        store['drr7']=round(float(totals['spend7']/totals['sales7'])*100,2)
    for r in c.execute("""SELECT nm_id,day,(data->>'ads')::float spend,
            (data->>'ad_clicks')::int clicks,(data->>'ad_orders')::int orders
            FROM agg_nm_day WHERE account_id=%(s)s AND nm_id=ANY(%(ids)s)
              AND day>=%(d)s::date-63 AND day<%(d)s AND data ? 'ads' ORDER BY day""",p):
        if r['spend'] is not None and r['day'] >= today-timedelta(days=14):
            spend[r['nm_id']]+=r['spend']
        if r['spend'] is not None:
            ads[r['nm_id']].append([r['day'].isoformat(),r['spend'],r['orders'],r['clicks']])
    if totals['spend14']:
        for nm, amount in spend.items():
            shares[nm]=round(amount/float(totals['spend14'])*100,2)
    return ads, shares, store


def finances(c, shop, ids, today, ads):
    """Daily realization only. Missing shop days or costs invalidate the window."""
    start=today-timedelta(days=14)
    ts=c.execute("SELECT * FROM tax_settings WHERE account_id=%s AND valid_from<%s ORDER BY valid_from DESC LIMIT 1",
                 (shop,today)).fetchone()
    if not ts or ts['regime']==pnl_real.IP or ts['valid_from']>start:
        return {}                                                                          
    coverage={r['row_date'] for r in c.execute("""SELECT DISTINCT row_date FROM raw_rows
        WHERE account_id=%s AND source='realization_daily' AND row_date>=%s AND row_date<%s""",(shop,start,today))}
    costs=defaultdict(list)
    for r in c.execute("""SELECT nm_id,valid_from,cost FROM cost_price WHERE account_id=%s
        AND nm_id=ANY(%s) AND valid_from<%s ORDER BY valid_from DESC""",(shop,ids,today)):
        costs[r['nm_id']].append((r['valid_from'],float(r['cost'])))
    periods={k:defaultdict(lambda:defaultdict(float)) for k in (7,14)}
    missing=set()
    for r in c.execute("""SELECT row_date,data FROM raw_rows WHERE account_id=%s AND source='realization_daily'
        AND row_date>=%s AND row_date<%s AND (data->>'nmId')::bigint=ANY(%s)""",(shop,start,today,ids)):
        d=r['data']; nm=int(d['nmId']); day=r['row_date']
        num=lambda key: float(d.get(key) or 0)
        qty=num('quantity'); base=num('retailAmount'); doc=d.get('docTypeName') or ''
        cost=next((v for dt,v in costs[nm] if dt<=day),None)
        g=dict(doc_type=doc,oper=d.get('sellerOperName') or '',bonus_type=d.get('bonusTypeName') or '',
               qty=qty,retail_disc=num('retailPriceWithDisc')*qty,retail_amount=base,for_pay=num('forPay'),
               acquiring=num('acquiringFee'),cost=qty*(cost or 0),log_sales=num('deliveryService'),log_returns=0,
               rebill_log=0,deliveries=num('deliveryAmount'),returns=num('returnAmount'),penalty=num('penalty'),
               additional=num('additionalPayment'),storage=num('paidStorage'),acceptance=num('paidAcceptance'),
               deduction=num('deduction')+num('cashbackAmount')+num('cashbackCommissionChange')-num('cashbackDiscount'))
        for n, cells in periods.items():
            if day<today-timedelta(days=n): continue
            if doc.lower() in ('продажа','возврат') and qty and (cost is None or cost<=0): missing.add((n,nm))
            pnl_real.accumulate(cells[nm],g)
    result=defaultdict(dict)
    for n,cells in periods.items():
        if any(today-timedelta(days=i) not in coverage for i in range(1,n+1)): continue
        for nm,cell in cells.items():
            if len({x[0] for x in ads[nm] if x[0]>=(today-timedelta(days=n)).isoformat()})<n:
                continue
                                                                                   
            advertising_sum=sum(x[1] for x in ads[nm] if x[0]>=(today-timedelta(days=n)).isoformat())
            cell['ads']=advertising_sum+cell['media']
            R=pnl_real.calc(cell,ts)
            if R[4]<=0 or R[6]<=0 or (n,nm) in missing: continue
            tag='7' if n==7 else '14d'
            result[nm].update({f'rev{tag}':R[4],f'margin{tag}_pct':100*R[57]/R[4],
                               f'avg_price{tag}':R[4]/R[6],f'var_pct{tag}':(-R[23]-R[25]-R[53])/R[4]})
    return result


def campaign_cpo(c,shop,ids,day):
    """Upstream estimate: share recipient-only orders by spend within each campaign/day."""
    result=defaultdict(list)
    for row in c.execute("""WITH parts AS (
        SELECT r.row_date d, r.data->>'advertId' campaign, (n->>'nmId')::bigint nm,
            sum((n->>'sum')::numeric) spend,sum((n->>'orders')::numeric) orders,
            sum((n->>'clicks')::numeric) clicks,
            bool_and(n ?& array['sum','orders','clicks','nmId'] AND n->>'sum' IS NOT NULL
                AND n->>'orders' IS NOT NULL AND n->>'clicks' IS NOT NULL) valid
        FROM raw_rows r CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(r.data->'apps')='array'
            THEN r.data->'apps' ELSE '[]' END) app
        CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(app->'nms')='array' THEN app->'nms' ELSE '[]' END) n
        WHERE r.account_id=%s AND r.source='ad_stats' AND r.row_date>=%s AND r.row_date<%s
        GROUP BY 1,2,3), attributed AS (
        SELECT *,sum(spend) OVER w total, sum(CASE WHEN spend=0 THEN orders ELSE 0 END) OVER w recipients,
            bool_and(valid) OVER w complete FROM parts WINDOW w AS (PARTITION BY campaign,d))
        SELECT d,nm,sum(spend) spend,sum(orders+recipients*spend/nullif(total,0)) orders,sum(clicks) clicks
        FROM attributed WHERE nm=ANY(%s) AND spend>0 GROUP BY d,nm HAVING bool_and(complete) ORDER BY d""",
        (shop,day-timedelta(days=63),day,ids)):
        result[row['nm']].append([row['d'].isoformat(),float(row['spend']),float(row['orders']),float(row['clicks'])])
    return result
