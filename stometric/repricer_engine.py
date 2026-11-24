# Исходный код репрайсера — Алексей Борисенко (Estetica-Arte/wb-repricer).
# Адаптация опубликована с разрешения правообладателя. См. docs/REPRICER.md.
"""Offline campaign rules adapted from Estetica-Arte/wb-repricer 36305a0. No I/O."""
import datetime
import math
import re
import statistics
from collections import defaultdict


def calculate(TODAY, META, art, stock, price_now, history, state, inputs):
    LAST = TODAY - datetime.timedelta(days=1)
    START = TODAY - datetime.timedelta(days=45)
    plan = {r['a']: r for r in META['rows']}
    STOCK_LIVE = bool(stock)
    HIST = history
    FF_ST = inputs.get('ff', {})
    TOWB = inputs.get('to_wb', {})
    PHOTOS = inputs.get('photos', {})
    FB_HOLD = inputs.get('holds', {})
    OPT = META.get('op_target', {})
    OP_ON = bool(OPT.get('enabled'))
    TURN = META.get('turnover', {})
    TURN_ON = bool(TURN.get('enabled'))
    TZONES = sorted(TURN.get('zones', []), key=lambda z: (z.get('max_days') is None, z.get('max_days') or 0))
    PMARG = inputs.get('finance', {})
    STORE = inputs.get('store', {})
    CPOD = inputs.get('cpo_daily', {})
    TOT_MIN = META.get('nostock_total_below', 20)
    SCARCE = META.get('scarce', {})
    SC_LEVELS = sorted(SCARCE.get('levels', []), key=lambda level: level['max_days'])
    SDAYS = inputs.get('stock_days', {})
    disc_now = inputs.get('discount', {})
    def full(price, key):
        discount = disc_now.get(key)
        return round(price / (1 - discount / 100)) if price and discount is not None and discount < 100 else None
    CTRL = set(META.get('ctrl', []))
    END = datetime.date.fromisoformat(META['end'])
    CAMP = datetime.date.fromisoformat(META['start'])
    FLOOR = META['floor_pct'] / 100
    YEL = META.get('yellow_at', 0.55)
    RED = META.get('red_at', 0.80)
    EXCL = set(META.get('exclude', []))
    COVER_CAP = META.get('cover_days',150)
    FREEZE = META.get('freeze', {})
    def _use(_x, k, days):
        if _x.get(f'margin{k}_pct') is None or not _x.get(f'avg_price{k}'): return False
        _x.update({'margin_pct':_x[f'margin{k}_pct'],'avg_price':_x[f'avg_price{k}'],'var_pct':_x.get(f'var_pct{k}') or _x.get('var_pct'),
                   'no_cost':_x.get(f'no_cost{k}',False),'margin_days':days}); return True
    if OP_ON and int(OPT.get('margin_days',28))==7:
        _min=float(OPT.get('margin_min_rev',20000))
        for _x in PMARG.values():
            ((_x.get('rev7') or 0)>=_min and _use(_x,'7',7)) or _use(_x,'14d',14) or _use(_x,'14',14)
    elif OP_ON and int(OPT.get('margin_days',28))==14:
        for _x in PMARG.values(): _use(_x,'14',14)
    def margin_of(a):
        """Маржинальность после налогов, % (None – нет данных или не заполнена себестоимость)."""
        x=PMARG.get(str(a)) or {}
        if x.get('no_cost') or x.get('margin_pct') is None:
            m=re.fullmatch(r'(.+)-[12]',str(a)); x=(PMARG.get(m.group(1)) or {}) if m else {}
            if x.get('no_cost'): return None
        return x.get('margin_pct')
    def _pm(a):
        x=PMARG.get(str(a)) or {}
        if x.get('no_cost') or x.get('margin_pct') is None or not x.get('avg_price'):
            m=re.fullmatch(r'(.+)-[12]',str(a)); x=(PMARG.get(m.group(1)) or {}) if m else {}
        return x if (x.get('margin_pct') is not None and x.get('avg_price') and not x.get('no_cost')) else None
    _VARS=[x['var_pct'] for x in PMARG.values() if x.get('var_pct') and not x.get('no_cost')]
    VAR_AVG=(sum(_VARS)/len(_VARS)) if _VARS else 0.35
    def margin_at(a,price):
        """Оценка маржинальности после налогов при цене price, %: расходы, зависящие от цены (комиссия, эквайринг, налог),
        остаются долей k, остальные (себестоимость, логистика, хранение, реклама) – прежней суммой на штуку.
        Маржа(p) = (1−k) − p0·(1−k−m)/p, где m и p0 – маржинальность и средняя цена продажи за период финотчёта."""
        x=_pm(a)
        if not x or not price: return None
        k=x.get('var_pct') or VAR_AVG; m=x['margin_pct']/100; p0=x['avg_price']
        return ((1-k)-p0*(1-k-m)/price)*100
    def price_for_margin(a,target_pct):
        """Минимальная цена, при которой маржинальность после налогов не ниже target_pct, ₽ (None – нет данных)."""
        x=_pm(a)
        if not x: return None
        k=x.get('var_pct') or VAR_AVG; m=x['margin_pct']/100; p0=x['avg_price']; den=1-k-target_pct/100
        return (p0*(1-k-m)/den) if den>0 else None
    def days_of(r):
        """Остаток дней артикула: таблица (WB + свой склад; для дубля A-1/A-2 – значение оригинала A, в таблице у дубля
        часто 0), без таблицы – запас по складам WB из движка."""
        src=TURN.get('days_source') or SCARCE.get('days_source','auto'); d=None
        if src=='calc': return SDC.get(str(r['a']),{}).get('days')                                                          
        a=str(r['a']); m=re.fullmatch(r'(.+)-[12]',a)
        if src in ('auto','sheet') and SDAYS:
            d=SDAYS.get(a)
            if m and m.group(1) in SDAYS: d=SDAYS[m.group(1)]
        elif src in ('auto','cover'): d=r.get('cover')
        return None if d is None else float(d)
    def zone_of(d):
        for z in TZONES:
            if z.get('max_days') is None or d<=z['max_days']: return z
        return None
    def scarce_of(r):
        """(дней, уровень) если артикул в дефиците, иначе None."""
        if not SC_LEVELS: return None
        d=days_of(r)
        if d is None: return None
        for lv in SC_LEVELS:
            if d<=lv['max_days']: return (d,lv)
        return None
    def ff_of(k):
        k=str(k)
        if k in FF_ST: return FF_ST[k]
        m=re.fullmatch(r'(.+)-\d+',k)
        return FF_ST.get(m.group(1)) if m else None
    def towb_of(k):
        k=str(k)
        if k in TOWB: return TOWB[k]
        m=re.fullmatch(r'(.+)-\d+',k)
        return TOWB.get(m.group(1)) if m else None
    def off_reason(k):
        """('nophoto'|'nostock', текст) если артикул не участвует в подъёме, иначе None."""
        k=str(k)
        if k in EXCL: return None
        if PHOTOS and PHOTOS.get(k)==0: return ('nophoto','в карточке WB нет фото — карточка не работает')
                                                                                                                             
        f=ff_of(k)
        if f is None: f=0                                                                                              
                                                                                                                                  
        w=stock.get(k,0) if STOCK_LIVE else (stock.get(k) if stock else None)
        if w is None: return None                                                                       
                                                                                                                                              
        if f+w<TOT_MIN: return ('nostock',f'нет на остатках: WB {w} шт. + фул {f} шт. = {w+f} шт., меньше {TOT_MIN}')
        return None
    PROMOS = inputs.get('promos', {})
    LOCO = PROMOS.get('loco', {})
    CAPS = PROMOS.get('cap', {})
    LOCO_KEEP=set(str(x) for x in META.get('loco_keep_promo',[]))                                             
                                                                                                                 
    EXIT_MULT=float(META.get('loco_exit_mult',2.0)); EXIT_MIN=float(META.get('loco_exit_min_pp',2.5)); EXIT_MAX=float(META.get('loco_exit_max_pp',4.0))
    PSTAT={str(k):v for k,v in (PROMOS.get('status') or {}).items()} if PROMOS else {}
                                                                                   
                                                                                 
                                                                                 
    FOLLOW=bool(META.get('follow_original',False))
                                                                               
                                                                                         
                                                                                      
    FOLLOW_GAP=float(META.get('follow_down_gap',5))

    days=[(START+datetime.timedelta(days=i)).isoformat() for i in range((LAST-START).days+1)]
    di={d:i for i,d in enumerate(days)}
    today_cnt = {}
    ANOM=set(str(x) for x in META.get('anomaly_days',[]))
    if ANOM & set(days):
        for k,a in art.items():
            for d in days:
                if d not in ANOM: continue
                i=di[d]; nb=[days[j] for j in range(max(0,i-3),min(len(days),i+4)) if days[j] not in ANOM]
                a['c'][d]=round(sum(a['c'].get(x,0) for x in nb)/len(nb)) if nb else 0
                a['p'][d]=[]
        pass

                                                                            
                                                                    
                                                                                                            
                                                                                                                 
                                                                                                               
                                                                                                             
                                                                                                                               
    SEASON_SRC=META.get('season_source','control'); SEASON_SERIES=META.get('season_series','mkt')
    cd=[sum(art[k]['c'].get(d,0) for k in CTRL if k in art) for d in days]
    season_used='control'
    if SEASON_SRC=='frequency':
        try:
            _mk=inputs.get('market', {}); _md={d:i for i,d in enumerate(_mk['days'])}
            _s=[(_mk[SEASON_SERIES][_md[d]] if d in _md and _md[d]<len(_mk[SEASON_SERIES]) else None) for d in days]
            _have=sum(1 for v in _s if v is not None)
            if _have>=len(days)*0.8:
                for i,v in enumerate(_s):
                    if v is None:
                        _p=next((_s[j] for j in range(i-1,-1,-1) if _s[j] is not None),None); _n=next((_s[j] for j in range(i+1,len(_s)) if _s[j] is not None),None)
                        _s[i]=(_p+_n)/2 if _p is not None and _n is not None else (_p if _p is not None else _n)
                cd=_s; season_used='frequency'
            else:
                pass
        except Exception as e:
            pass
    mc=statistics.mean(cd) or 1
    IDX=[max(0.25,statistics.mean(cd[max(0,i-3):min(len(days),i+4)])/mc) for i in range(len(days))]

    def cdf(k,lam):
                                                                                                  
                                                                                 
        return sum(math.exp(i*math.log(lam)-lam-math.lgamma(i+1)) for i in range(int(k)+1)) if lam>0 else 1.0
    def thr_of(E):
        if E<=0: return 0
        c=0.0
        for k in range(0,int(E)+2):
            c+=math.exp(k*math.log(E)-E-math.lgamma(k+1))
            if c>=0.10: return max(k-1,0)
        return int(E)

                                                                          
                                                                                                                      
                                                                                                                       
                                                                                                                                   
                                                                                                                      
                                                                                                                                   
    def cpo_eval(r,k):
        CR=OPT.get('loco_cpo') or {}
        if not (OP_ON and CR and LOCO.get(k) and CPOD.get(k)): return None
        dd={d:(sp,o,kk) for d,sp,o,kk in CPOD[k]}
        NEED=float(CR.get('orders',30)); MAXD=int(CR.get('max_days',7)); LO,HI=float(CR.get('min',180)),float(CR.get('max',220))
        b0=(TODAY-datetime.timedelta(days=56)).isoformat()
        wk=[[0.0,0.0] for _ in range(7)]
        for d,(sp,o,kk) in dd.items():
            if b0<=d<today_s: w=datetime.date.fromisoformat(d).weekday(); wk[w][0]+=sp; wk[w][1]+=o
        S=sum(x[0] for x in wk); O=sum(x[1] for x in wk); avg=S/O if O else None
        fw=[((x[0]/x[1])/avg if (avg and x[1]>=10) else 1.0) for x in wk]
        def win(ds):
            sp=sum(dd.get(d,(0,0,0))[0] for d in ds); o=sum(dd.get(d,(0,0,0))[1] for d in ds); kk=sum(dd.get(d,(0,0,0))[2] for d in ds)
            wf=(sum(dd.get(d,(0,0,0))[0]*fw[datetime.date.fromisoformat(d).weekday()] for d in ds)/sp) if sp else 1.0
            return sp,o,kk,wf
        ds=[]; o=0.0; d=LAST
        for _ in range(14):
            ds.append(d.isoformat()); o+=dd.get(d.isoformat(),(0,0,0))[1]
            if o>=NEED: break
            d-=datetime.timedelta(days=1)
        sp,o,kk,wf=win(ds)
        res={'min':LO,'max':HI,'need':int(NEED)}
        if o>=NEED*0.5 and sp>0:
            raw=sp/o; adj=raw/wf
            res.update({'now':round(adj),'raw':round(raw),'s':round(sp),'o':round(o,1),'from':ds[-1],'to':ds[0],'wf':round(wf,2),
                        'zone':'stop' if adj>HI else ('half' if adj>LO else 'ok')})
        else:
            res.update({'now':None,'s':round(sp),'o':round(o,1),'zone':'few'})
                                                                                                                       
        pds=[]; po=0.0; d=datetime.date.fromisoformat(ds[-1])-datetime.timedelta(days=1)
        for _ in range(14):
            pds.append(d.isoformat()); po+=dd.get(d.isoformat(),(0,0,0))[1]
            if po>=NEED: break
            d-=datetime.timedelta(days=1)
        psp,po,pkk,pwf=win(pds)
        if po>=NEED*0.5 and psp>0:
            padj=psp/po/pwf
            res['prev']={'now':round(padj),'raw':round(psp/po),'o':round(po,1),'from':pds[-1],'to':pds[0],'zone':'stop' if padj>HI else ('half' if padj>LO else 'ok')}
        lu=r.get('last_up')
                                                                                                             
        if lu and lu['d']>=META['start'] and lu['d']<today_s and (TODAY-datetime.date.fromisoformat(lu['d'])).days<=14:
            sd=datetime.date.fromisoformat(lu['d']); aft=[]; o_a=0.0; d=sd+datetime.timedelta(days=1)
            while d<=LAST and len(aft)<MAXD:
                aft.append(d.isoformat()); o_a+=dd.get(d.isoformat(),(0,0,0))[1]
                if o_a>=NEED: break
                d+=datetime.timedelta(days=1)
            bef=[(sd-datetime.timedelta(days=i)).isoformat() for i in range(1,8)]
            sa,oa,ka,wfa=win(aft); sb,ob,kb,wfb=win(bef)
            ready=(oa>=NEED) or (len(aft)>=MAXD)
            cb=(ob/kb) if kb else None
            exp=(ka*cb/wfa) if cb else None
            drop=bool(exp is not None and exp>=3 and oa<=thr_of(exp))
            res['after']={'step':lu['d'],'from':lu['from'],'to':lu['to'],'o':round(oa,1),'days':len(aft),'ready':ready,
                          'cpo':round(sa/oa/wfa) if oa else None,'cpo_before':round(sb/ob/wfb) if ob else None,
                          'conv':round(oa/ka*100,2) if ka else None,'conv_before':round(cb*100,2) if cb else None,
                          'exp':round(exp,1) if exp is not None else None,'drop':drop}
        return res

    L7=days[-7:]
    rows=[]
    for k,a in art.items():
        q=[a['c'].get(d,0) for d in days]
        if sum(q)==0 or k in EXCL: continue
        p=[];carry=None;psrc=[]
        for d in days:
            v=HIST.get(d,{}).get(k)                                                                  
            s='hist' if v is not None else 'ord'
            if v is None and a['p'].get(d):
                v=a['p'][d]                                                         
            if v is not None: carry=v
            p.append(carry); psrc.append(s)
        f=next((x for x in p if x is not None),None)
        if f is None: continue
        p=[x if x is not None else f for x in p]
        steps=[];prev=None
        for i,d in enumerate(days):
                                                                                               
                                                                                           
            seam = i>0 and psrc[i]!=psrc[i-1]
            if prev is not None and not seam:
                if p[i]>=prev*1.008: steps.append({'d':d,'from':round(prev),'to':round(p[i]),'up':1})
                elif p[i]<=prev*0.992: steps.append({'d':d,'from':round(prev),'to':round(p[i]),'up':0})
            prev=p[i]
        ups=[s for s in steps if s['up']]
        last_up=ups[-1] if ups else None
                                                                                    
                                                                      
        ups_camp=[s for s in ups if s['d']>=META['start']]
        pl=plan.get(k,{})
        anchor=pl.get('anchor') or round(p[0]); src=pl.get('src','старт')
        base14=sum(q[-14:])/14; q7=sum(q[-7:])/7
        st=stock.get(str(k))
        if st==0: st=None                                                                             
        cover=(st/base14) if (st is not None and base14>0) else None
        if last_up:
            si=di[last_up['d']]; bd=list(range(max(0,si-14),si))
            base=(sum(q[i]/IDX[i] for i in bd)/len(bd)) if bd else base14
            win=list(range(si,len(days))); O=sum(q[i] for i in win); E=base*sum(IDX[i] for i in win); n=len(win)
        else:
            base=sum(q[i]/IDX[i] for i in range(len(days)-14,len(days)))/14
            O=sum(q[-4:]); E=base*sum(IDX[-4:]); n=4
        tier='A' if base>=3 else ('B' if base>=1 else 'C')
        rows.append({'a':k,'nm':sorted(a['nm'])[0],'q':q,'p':p,'steps':steps,'last_up':last_up,
                     'up_camp':(ups_camp[-1] if ups_camp else None),
          'q5':sum(q[-5:])/5,
          'base':base,'O':O,'E':E,'n':n,'need':{'A':4,'B':7,'C':4}[tier],'tier':tier,
          'stock':st,'cover':cover,'p_now':p[-1],'q7':q7,'base14':base14,'today':today_cnt.get(k,0),
          'anchor':anchor,'src':src,'qjun':pl.get('qjun'),'tgt_pct':pl.get('tgt_pct'),
          'plan_mode':pl.get('mode','поднимать'),'now_pct':(p[-1]/anchor-1)*100,
          'p_ord':p[-1],'p_fact':price_now.get(str(k))})

                                                                                                
    stale=0
    for r in rows:
        if r['p_fact']:
            if abs(r['p_fact']-r['p_ord'])>=2: stale+=1
            r['p_now']=r['p_fact']; r['now_pct']=(r['p_fact']/r['anchor']-1)*100

                                                                 
                                                                                         
                                                                                      
                                                                                  
    JUN_DAY=META['june_orders_day']
                                                                                                                                    
                                                                                                                           
                                                                                                  
    SDC={}
    _byrow={str(r['a']):r for r in rows}
                                                                                                                                
                                                                                                                           
                                                                                                                              
    SEASON = inputs.get('season', {})
    SEAS_ON=bool(TURN.get('season')) and bool(SEASON.get('coefs'))
    def _season_f():
        co={int(k):float(v) for k,v in SEASON['coefs'].items()}; idx={0:1.0}
        for k in range(1,12):
            m=(TODAY.month-1+k)%12+1; idx[k]=idx[k-1]*co[m]
        idx[-1]=1.0/co[TODAY.month]
        def f(d):
            k=(d.year-TODAY.year)*12+d.month-TODAY.month
            return idx[-1] if k==-1 else idx[k%12]
        return f
    SEAS_F=_season_f() if SEAS_ON else None
    def season_days_left(stock,speed,window):
        if stock<=0: return 0.0
        win=[TODAY-datetime.timedelta(days=i) for i in range(1,window+1)]
        base=speed/(sum(SEAS_F(d) for d in win)/window); d=TODAY; n=0.0
        while n<3650:
            daily=base*SEAS_F(d)
            if stock<=daily: return n+stock/daily
            stock-=daily; n+=1; d+=datetime.timedelta(days=1)
        return 3650.0
    def _sdc(r):
        a=str(r['a'])
        wb=int(stock.get(a,0) or 0) if STOCK_LIVE else int(r.get('stock') or 0)
        ff=ff_of(a); q5=r['q5']; tot=wb+(ff or 0)
                                                                                                              
                                                                                                 
        short=int(OPT.get('speed_short_days',5)) if OP_ON else 5
        long=int(OPT.get('speed_long_days',28)) if OP_ON else 28
        need=int(OPT.get('speed_min_orders',3)) if OP_ON else 3
        qq=r['q']
        q28=sum(qq[-28:])/28
        q_short=sum(qq[-short:])/short if short else q5
        q_long=sum(qq[-long:])/long if long else 0
        if sum(qq[-short:])>=need: sp,win=q_short,short
        elif q_long>0: sp,win=q_long,long
        else: sp,win=0.0,None
                                                                                                                                                                                                                         
                                                                                                                                   
        to_wb=int(towb_of(a) or 0)                                                                                                                      
        tot=wb+(ff or 0)+to_wb
        if SEAS_ON:
            days=season_days_left(tot,sp,win) if sp>0 else (9999.0 if tot>0 else 0.0)
        else:
            days=(tot/sp) if sp>0 else (9999.0 if tot>0 else 0.0)
        return {'days':round(min(days,9999.0),1),'wb':wb,'ff':ff,'to_wb':to_wb,'q5':round(q5,1),'q28':round(q28,2),'win':win,
                'nosales':bool(sp==0 and tot>0),'out':tot<=0,'season':SEAS_ON,'of':None}
    for r in rows:
        a=str(r['a']); m=re.fullmatch(r'(.+)-[12]',a)
        if m and m.group(1) in _byrow:
            o=_sdc(_byrow[m.group(1)]); own=_sdc(r)
            SDC[a]={**o,'of':m.group(1),'wb_own':own['wb'],'q5_own':own['q5']}
        else: SDC[a]=_sdc(r)
    OFF={r['a']:off_reason(r['a']) for r in rows if off_reason(r['a'])}
    FLOWROWS=[r for r in rows if r['a'] not in OFF]                                                    
    flow_now=sum(r['q7'] for r in FLOWROWS)
    flow_abs=flow_now/JUN_DAY-1                                                                       
    camp=[i for i,d in enumerate(days) if d>=META['start']]
    pre_end=camp[0] if camp else len(days)
    for r in rows:
        st_a=state['arts'].setdefault(r['a'],{'strikes':0,'pause_until':None})
                                                                                                            
                                                                                                              
                                                                                                                   
                                                                                                               
                                                                                                                
                                                                                           
        bd=list(range(max(0,pre_end-14),pre_end))
        if len(bd)==14 and pre_end-14>=0:
            st_a['cbase']=round(sum(r['q'][i]/IDX[i] for i in bd)/14,4)
        elif 'cbase' not in st_a:
            st_a['cbase']=round(sum(r['q'][i]/IDX[i] for i in bd)/len(bd),4) if bd else round(r['base14'],4)
        r['cbase']=st_a['cbase']
        r['cexp']=r['cbase']*sum(IDX[i] for i in camp)
        r['cact']=sum(r['q'][i] for i in camp)
        r['spent']=((r['cexp']-r['cact'])/(FLOOR*r['cexp'])) if r['cexp']>0 else 0.0
        r['cdrop']=(r['cact']/r['cexp']-1) if r['cexp']>0 else 0.0
    NC=[r for r in FLOWROWS if r['a'] not in CTRL]
    exp_tot=sum(r['cexp'] for r in NC); act_tot=sum(r['cact'] for r in NC)
    drop_now=(act_tot/exp_tot-1) if exp_tot>0 else 0.0
    spent_tot=((exp_tot-act_tot)/(FLOOR*exp_tot)) if exp_tot>0 else 0.0
                                                                                                 
    MINDAYS=4
    zone='green' if len(camp)<MINDAYS else ('red' if spent_tot>=RED else ('yellow' if spent_tot>=YEL else 'green'))
    if season_used=='frequency':
                                                                                                        
        season=(statistics.mean(cd[-7:])/mc-1) if mc else 0.0
    else:
        season=(sum(r['q7'] for r in rows if r['a'] in CTRL)/max(0.01,sum(r['qjun'] or 0 for r in rows if r['a'] in CTRL))-1) if CTRL else 0.0
    flow_price=drop_now
    days_left=max(1,(END-TODAY).days); rem_steps=max(1,math.ceil(days_left/3.5))
    def fmt(n): return f'{round(n):,}'.replace(',',' ')
    today_s=TODAY.isoformat(); acts=[]
    for r in rows:
        k=r['a']; s=state['arts'].get(k,{'strikes':0,'pause_until':None})
        thr=thr_of(r['E'])
        tgt=r['tgt_pct'] if r['tgt_pct'] is not None else META['target_pct']
        t_days=days_of(r) if TURN_ON else None; tz=None
        if TURN_ON and t_days is not None and tgt and tgt>0:                                                    
            tz=zone_of(t_days)
            if tz: tgt=float(tz['tgt'])
        op_goal=None
                                                                                                                                
                                                                                                      
        _mg=margin_of(k)
        _ld=max(1,int(OPT.get('low_days',7))) if OP_ON else 7
        _qw=sum(r['q'][-_ld:])/_ld
        _low_op=float(OPT.get('low_op', OPT.get('over_op',15)))
        lowq=bool(OP_ON and _mg is not None and _mg>_low_op and _qw<float(OPT.get('low_q',3.0))
                  and t_days is not None and t_days>float(OPT.get('low_min_days',60)))
        r['lowq']={'q7':round(_qw,2),'none':_qw==0,'days':_ld} if lowq else None
        if OP_ON and tz is not None or (OP_ON and t_days is None):
            _loco=bool(LOCO.get(k))
            if lowq: op_goal=_low_op
            elif t_days is not None and t_days>float(TURN.get('no_raise_days', TURN.get('over_days',250))): op_goal=float(OPT.get('over_op',15))
            elif _loco: op_goal=float(OPT.get('loco_op',8))
            else:
                _z=[z for z in sorted(OPT.get('zones',[]),key=lambda z:z['max_days']) if t_days is not None and t_days<=z['max_days']]
                op_goal=float((_z[0] if _z else (sorted(OPT.get('zones',[{'op':20}]),key=lambda z:z.get('max_days',0))[-1]))['op'])
            _preq=price_for_margin(k,op_goal)
            if _preq and r.get('anchor'):
                tgt=(_preq/r['anchor']-1)*100
                tgt=min(tgt,r['now_pct']+float(OPT.get('max_raise_pp',25)))
            else: op_goal=None                                                                                    
        gap=tgt-r['now_pct']
        step=max(0.0,min(float(OPT.get('step_max_pp',2.5)) if OP_ON else 2.5,gap/rem_steps))
        half = (zone=='yellow') or (r['spent']>=YEL and r['cexp']>=8)
        CP=cpo_eval(r,k); r['cpo']=CP
        cpo_half = bool(CP and CP.get('zone')=='half')
        if half or cpo_half: step=step/2
        new=round(r['anchor']*(1+(r['now_pct']+step)/100))
        sc=scarce_of(r); r['scarce']=None
        if sc:
            sc_days,lv=sc
            if not tz: tgt=tgt+float(lv.get('tgt_plus',0))                                                      
            gap=tgt-r['now_pct']
            step=max(0.0,min(float(lv.get('step_max',5.0)),max(gap/rem_steps,float(lv.get('step_min',0))),max(gap,0.0)))
            if half and not SCARCE.get('ignore_half',True): step=step/2
            new=round(r['anchor']*(1+(r['now_pct']+step)/100))
            r['scarce']={'days':round(sc_days,1),'level':lv['max_days'],'tgt':round(tgt,1),'step':round(step,1)}
                                                                                             
                                                                                                      
        NO_UP_DAYS=float(TURN.get('no_raise_days',TURN.get('over_days',250)))
        over=bool(tz) and t_days>NO_UP_DAYS
        no_up=(bool(tz) and t_days>NO_UP_DAYS) or lowq
        sc_nopause=TURN_ON and bool(sc) and sc[0]<=float(TURN.get('scarce_ignore_pause_days',50))
        mgp=margin_of(k); DMIN=(_low_op if lowq else float(OPT.get('over_op',15))) if (OP_ON and op_goal is not None) else float(TURN.get('down_min_margin_pct',12))                                               
        r['op_goal']=op_goal
        r['turn']={'days':round(t_days,1),'tgt':tgt,'over':over,'no_up':no_up,'zone':tz.get('max_days'),'down':False} if tz else None
                                                                                                                          
        down_new=None; down_why=None
                                                                                                                   
        D_STEP=float(OPT.get('down_step_pp',TURN.get('down_step_pp',2.0))) if OP_ON else float(TURN.get('down_step_pp',2.0))
        D_EVERY=int(OPT.get('down_every_days',TURN.get('down_every_days',7))) if OP_ON else int(TURN.get('down_every_days',7))
        if lowq:
            D_STEP=float(OPT.get('low_step_none_pp',3.0)) if r['q7']==0 else float(OPT.get('low_step_pp',2.0))
            D_EVERY=int(OPT.get('low_every_days',2))
        def _applied(d0):
                                                                                                                   
            if d0 not in days: return True
            _i=days.index(d0); _pb=r['p'][_i-1] if _i>0 else None
            _after=[v for v in r['p'][_i:] if v]+([r['p_now']] if r.get('p_now') else [])
            return bool(_pb) and any(v<=_pb*0.99 for v in _after)
        if (over or lowq) and r['now_pct']>tgt+0.5:
            _dl=s.get('down_last'); _ago=(TODAY-datetime.date.fromisoformat(_dl)).days if _dl else 999
            if OP_ON:
                                                                                                                        
                if _dl and _ago>=1 and not _applied(_dl):
                    if s.get('down_stop')==_dl: s.pop('down_stop',None)
                    if s.get('down_start')==_dl: s.pop('down_start',None)
                    s['down_last']=None; _dl=None; _ago=999
                                                                                                                
                _ds=s.get('down_start')
                                                                                                                                        
                                                                                                                                       
                if lowq and _ds and _applied(_ds) and (TODAY-datetime.date.fromisoformat(_ds)).days>=2:
                    _n=(LAST-datetime.date.fromisoformat(_ds)).days
                    _qa=sum(q for d,q in zip(days,r['q']) if _ds<d)/max(1,_n)
                    _qb=sum(q for d,q in zip(days,r['q']) if (datetime.date.fromisoformat(_ds)-datetime.timedelta(days=7)).isoformat()<=d<_ds)/7
                    r['lowq'].update({'q_before':round(_qb,2),'q_after':round(_qa,2),'since':_ds})
                    _need=max(float(OPT.get('low_ok_min',1.0)),2*_qb)
                    if _qa>=_need and _qa>0: s['down_ok']=_ds; s['down_ok_need']=round(_need,2)
                                                                                                              
                if lowq and s.get('down_ok') and r['q7']<float(s.get('down_ok_need') or 1.0)*0.6:
                    for _k in ('down_ok','down_ok_need','down_start'): s.pop(_k,None)
                if lowq: _ds=None
                if _ds and (TODAY-datetime.date.fromisoformat(_ds)).days>=8 and not s.get('down_stop'):
                    if not _applied(_ds): s.pop('down_start',None)
                    else:
                        _e=(datetime.date.fromisoformat(_ds)+datetime.timedelta(days=7)).isoformat(); _b=(datetime.date.fromisoformat(_ds)-datetime.timedelta(days=7)).isoformat()
                        _qa=sum(q for d,q in zip(days,r['q']) if _ds<d<=_e); _qb=sum(q for d,q in zip(days,r['q']) if _b<=d<_ds)
                        if _qa<=_qb: s['down_stop']=_ds; s['down_stop_q']=[_qa,_qb]
                        else: s.pop('down_start',None)                                                                                  
            if len(camp)<MINDAYS: down_why='кампания только началась'
            elif r['cdrop']>=drop_now and not OP_ON: down_why=f'заказы к базе {r["cdrop"]*100:+.0f}% не хуже портфеля ({drop_now*100:+.0f}%)'
            elif lowq and s.get('down_ok') and s.get('down_ok')==s.get('down_start'):
                _x=r['lowq'] or {}
                down_why=f'после снижений с {s["down_ok"][8:10]}.{s["down_ok"][5:7]} заказы выросли ({_x.get("q_before","?")} → {_x.get("q_after","?")} в день) – цену держим'
            elif OP_ON and s.get('down_stop') and not lowq:
                _st=s['down_stop']; _q=s.get('down_stop_q')
                down_why=f'снижения с {_st[8:10]}.{_st[5:7]} не дали заказов'+(f' ({_q[0]} шт. за 7 дней после против {_q[1]} до)' if _q else '')+' – дальше не снижаем'
            else:
                _pmin=price_for_margin(k,DMIN); _mnow=margin_at(k,r['p_now'])
                if _pmin is None: down_why='нет данных о маржинальности'
                elif _ago<D_EVERY: down_why=f'снижали {_ago} дн. назад, следующее снижение – через {D_EVERY} дн.'
                else:
                    _np=max(r['now_pct']-D_STEP,tgt)
                    _bp=max(round(r['anchor']*(1+_np/100)),math.ceil(_pmin))                                               
                    if _bp<r['p_now']*0.998: down_new=_bp
                    elif _pmin>=r['p_now']*0.998: down_why=f'маржинальность после налогов при текущей цене {_mnow:.1f}% – ниже {DMIN:g}% опускаться нельзя (граница {fmt(_pmin)} ₽)'
                    else: down_why='цена уже у цели зоны'
                                             
        own=(r['q7']/r['qjun']-1) if (r.get('qjun') and r['qjun']>=0.5) else None
        lab='к июню' if r['src']=='июнь' else 'к цене старта'
        act=kind=note=None
                                                                                      
        cpo_act=None; _dm=lambda d: f'{d[8:10]}.{d[5:7]}'
        if CP and not sc_nopause and gap>0.3:
            AF=CP.get('after')
            if AF and s.get('cpo_done')!=AF['step']:
                if not AF['ready']:
                    cpo_act=(f'Ждать – CPO после шага: {AF["o"]:.0f} из {CP["need"]} заказов','wait',
                             f'цену подняли {_dm(AF["step"])} ({fmt(AF["from"])} → {fmt(AF["to"])} ₽); день смены цены не считаем, решение – после {CP["need"]} рекламных заказов (свои + других артикулов), но не позже чем через 7 дн.',None,False)
                elif (AF['o']>=CP['need'] and AF['cpo'] and AF['cpo']>CP['max'] and AF['drop'] and r['up_camp']
                      and (not AF['cpo_before'] or AF['cpo_before']<=CP['max'] or AF['cpo']>=AF['cpo_before']*1.15)):
                                                                                                                         
                    _b=min(int(AF['from']),r['p_now'])
                    cpo_act=(f'Откатить до {fmt(_b)} ₽','back',
                             f'CPO после подъёма {AF["cpo"]} ₽ при пределе {CP["max"]:g} ₽ (до шага {AF["cpo_before"]} ₽); конверсия клик → заказ {AF["conv"]}% против {AF["conv_before"]}% – падение не случайное, цена мешает рекламе: возвращаем цену до шага, пауза 14 дн.',_b,True)
                elif AF['o']>=CP['need'] and AF['cpo'] and AF['cpo']>CP['max'] and (CP.get('now') is None or CP['now']>CP['max']):
                    _why=(f'конверсия клик → заказ не упала ({AF["conv"]}% против {AF["conv_before"]}%)' if not AF['drop']
                          else f'CPO был выше предела и до шага ({AF["cpo_before"]} ₽) и почти не вырос')
                    cpo_act=(f'Держать – CPO {CP.get("now") or AF["cpo"]} ₽ выше {CP["max"]:g}','hold',
                             f'CPO сейчас {CP.get("now") or "—"} ₽; после подъёма {_dm(AF["step"])} был {AF["cpo"]} ₽ (до шага {AF["cpo_before"]} ₽), но {_why} – причина не в цене: проверьте ставки и кластеры. Цену не поднимаем, пока CPO не опустится ниже {CP["max"]:g} ₽',None,True)
                elif AF['o']<CP['need'] and AF['drop'] and r['up_camp']:
                    _b=min(int(AF['from']),r['p_now'])
                    cpo_act=(f'Откатить до {fmt(_b)} ₽','back',
                             f'за 7 дн. после подъёма только {AF["o"]:.0f} рекламных заказов, конверсия клик → заказ {AF["conv"]}% против {AF["conv_before"]}% до шага – падение не случайное: возвращаем цену до шага, пауза 14 дн.',_b,True)
                else:
                    s['cpo_done']=AF['step']                                                        
            if cpo_act is None and CP.get('zone')=='stop':
                cpo_act=(f'Держать – CPO {CP["now"]} ₽ выше {CP["max"]:g}','hold',
                         f'CPO за последние {CP["o"]:.0f} рекламных заказов ({_dm(CP["from"])}–{_dm(CP["to"])}) – {CP["now"]} ₽ при пределе {CP["max"]:g} ₽: подъём остановлен, пока CPO не опустится ниже предела',None,False)
        frz=FREEZE.get(k)
        if k in CTRL:
            act,kind='Не трогать','ctrl'; note=f'контрольная группа — по ней считается сезон, цена заморожена до {END.strftime("%d.%m")}'
        elif frz and frz['until']>today_s:
                                                                                        
                                                                                              
                                        
            u=datetime.date.fromisoformat(frz['until'])
            act,kind=f'Не трогать до {u.strftime("%d.%m")}','ctrl'
            note=f'{frz.get("why","заморожен")}: цена зафиксирована владельцем, выход из акции поднимает ДРР — лестница по нему не считается'
        elif k in FB_HOLD and FB_HOLD[k]['until']>today_s:
                                                                                                
                                                                                           
            hb=FB_HOLD[k]; u=datetime.date.fromisoformat(hb['until'])
            act,kind=f'Отложено до {u.strftime("%d.%m")}','skip'
            note=f'отметка сотрудника от {hb.get("from","")[8:10]}.{hb.get("from","")[5:7]}: {hb.get("why","не ставим")} — до {u.strftime("%d.%m")} артикул не поднимается и не откатывается'
        elif k in OFF:
                                                                                               
                                                                                                              
            okind,why=OFF[k]
            act,kind={'nophoto':'Нет фото на WB','unlisted':'Не выставлен на складах'}.get(okind,'Нет на остатках'),'off'
            note=why+' — в подъёме цен не участвует, заказы не идут в расчёт бюджета потока'
        elif down_new is not None:
            new=down_new; step=0.0
            act,kind=f'Снизить до {fmt(down_new)} ₽','back'
            _lq=r.get('lowq')
            note=((f'мало заказов: {_lq["q7"]:g} заказа в день за {_lq.get("days",7)} дней при ОП выше {_low_op:g}% – снижаем быстрее'
                   +(f' (с {_lq["since"][8:10]}.{_lq["since"][5:7]}: было {_lq["q_before"]:g}, стало {_lq["q_after"]:g} в день)' if _lq.get('since') else '')+'; ') if _lq else '')+((f'затоварен: остаток на {t_days:.0f} дн. (порог {NO_UP_DAYS:g}), ' if over else f'остаток на {t_days:.0f} дн., ') + ('' if op_goal is not None else f'цена {r["now_pct"]:+.1f}% при цели зоны {tgt:+.0f}%, ') +
                  f'заказы к базе {r["cdrop"]*100:+.0f}% против {drop_now*100:+.0f}% по портфелю; маржинальность после налогов после снижения ≈ {margin_at(k,down_new):.1f}% (граница {DMIN:g}% – {fmt(price_for_margin(k,DMIN))} ₽) – '
                  f'снижаем на {D_STEP:g} п.п., следующее снижение не раньше чем через {D_EVERY} дн.'+((f' · через {D_EVERY} дн. сверим скорость продаж: выросла вдвое (и не меньше {OPT.get("low_ok_min",1.0):g} в день) – держим цену, нет – следующий шаг' if _lq else ' · через 7 дней после начала серии снижений сверим заказы с неделей до неё') if OP_ON else ''))
            s['down_last']=today_s; s['strikes']=0; s['pause_until']=None; r['turn']['down']=True
            if OP_ON and not s.get('down_start'): s['down_start']=today_s                                                           
        elif COVER_CAP is not None and r['cover'] is not None and r['cover']>COVER_CAP:
            act,kind='Не поднимать','deep'; note=f'запас {r["cover"]:.0f} дней при пороге {COVER_CAP} — нужна распродажа, а не подъём'
        elif s.get('pause_until') and s['pause_until']>today_s and not sc_nopause:
            left=(datetime.date.fromisoformat(s['pause_until'])-TODAY).days
            act,kind=f'Пауза, ещё {left} дн.','pause'; note=f'ждём восстановления: факт {r["O"]} при ожидании {r["E"]:.0f}'
        elif zone=='red':
            act,kind='Стоп (лимит потока)','pause'
            note=f'портфель уже на {drop_now*100:+.0f}% к базе — израсходовано {spent_tot*100:.0f}% лимита −{FLOOR*100:.0f}%'
        elif r['spent']>=1.5 and r['cexp']>=20 and r['O']<=thr and r['E']>=3 and r['up_camp'] and not sc_nopause:
            back=round(r['anchor']*(1+(r['now_pct']-max(step,1.0))/100))
            back=min(back,r['p_now']); new=back                                                                                           
            act,kind=f'Откатить до {fmt(back)} ₽','back'
            note=f'бюджет перерасходован: {r["cdrop"]*100:+.0f}% к базе с начала кампании (лимит −{FLOOR*100:.0f}%), падение подтверждено и коротким окном'
            s['pause_until']=(TODAY+datetime.timedelta(days=14)).isoformat(); s['strikes']=0
        elif r['spent']>=1.5 and r['cexp']>=20 and r['O']<=thr and r['E']>=3 and not sc_nopause:
                                                                                            
                                                                                
            act,kind='Держать — цену не поднимали','hold'
            note=f'{r["cdrop"]*100:+.0f}% к базе, но с {CAMP.strftime("%d.%m")} не было ни одного шага кампании — падение не ценовое, откат ничего не вернёт'
            s['pause_until']=(TODAY+datetime.timedelta(days=7)).isoformat(); s['strikes']=0
        elif r['spent']>=1.0 and r['cexp']>=8 and not sc_nopause:
            act,kind='Бюджет исчерпан — держать','hold'
            note=f'{r["cdrop"]*100:+.0f}% к базе с начала кампании при лимите −{FLOOR*100:.0f}%: цену не поднимаем, пока поток не вернётся'
        elif no_up:
            act,kind='Не поднимать','deep'
            note=(f'большой запас: остаток на {t_days:.0f} дн. при пороге {NO_UP_DAYS:g} – цену не поднимаем (цель зоны {tgt:+.0f}%, сейчас {r["now_pct"]:+.1f}%)'
                  +(f'; снижение не предлагаем: {down_why}' if down_why else ''))
        elif cpo_act:
            act,kind,note=cpo_act[0],cpo_act[1],cpo_act[2]
            if kind=='back': new=cpo_act[3]; step=0.0; s['strikes']=0; s['pause_until']=(TODAY+datetime.timedelta(days=14)).isoformat()
            if cpo_act[4]: s['cpo_done']=CP['after']['step']
        elif OP_ON and LOCO.get(k) and gap>0.3 and (
                (STORE.get('drr7') is not None and STORE['drr7']>float(OPT.get('drr_max',5)))
                or (not OPT.get('loco_cpo') and (PMARG.get(k) or {}).get('drr7') is not None and (PMARG.get(k) or {}).get('drr_base')
                    and PMARG[k]['drr7']>PMARG[k]['drr_base']*float(OPT.get('loco_drr_rise',1.25)))):
            _x=PMARG.get(k) or {}
            act,kind='Держать – ДРР растёт','hold'
            note=(f'локомотив: подъём остановлен, чтобы не разгонять ДРР – ДРР магазина за 7 дн. {STORE.get("drr7")}% (предел {OPT.get("drr_max",5)}%), '
                  f'ДРР артикула {_x.get("drr7")}% против {_x.get("drr_base")}% в базе (предел роста ×{OPT.get("loco_drr_rise",1.25)})')
        elif gap<=0.3:
            act,kind='Держать','done'; note=(f'цель ОП {op_goal:g}% достигнута: при текущей цене ОП после налогов ≈ {margin_at(k,r["p_now"]):.1f}%' if op_goal is not None else f'цель {tgt:+.0f}% {lab} достигнута (сейчас {r["now_pct"]:+.1f}%)')
        elif r['n']<r['need'] and r['last_up'] and not (CP and CP.get('after') and s.get('cpo_done')==CP['after']['step']):
            act,kind=f'Ждать {r["need"]-r["n"]} дн.','wait'
            note=f'после шага {r["last_up"]["d"][8:10]}.{r["last_up"]["d"][5:7]} прошло {r["n"]} дн., для тира {r["tier"]} нужно {r["need"]}'
        elif r['O']<=thr and r['E']>=3 and not sc_nopause:
            if s['strikes']>=1 and r['up_camp']:
                back=round(r['anchor']*(1+(r['now_pct']-step)/100)) if step>0 else round(r['p_now']*0.985)
                back=min(back,r['p_now']); new=back                                                                       
                act,kind=f'Откатить до {fmt(back)} ₽','back'
                note=f'падение подтвердилось дважды: факт {r["O"]} при ожидании {r["E"]:.0f} (порог {thr})'
                s['strikes']=0; s['pause_until']=(TODAY+datetime.timedelta(days=14)).isoformat()
            elif s['strikes']>=1:
                act,kind='Держать — цену не поднимали','hold'
                note=f'падение подтвердилось дважды, но с {CAMP.strftime("%d.%m")} не было ни одного шага — причина не в цене'
                s['strikes']=0; s['pause_until']=(TODAY+datetime.timedelta(days=7)).isoformat()
            else:
                act,kind='Пауза 7 дней','pause'
                note=f'факт {r["O"]} при ожидании {r["E"]:.0f} — ниже порога {thr}, это не шум'
                s['strikes']=1; s['pause_until']=(TODAY+datetime.timedelta(days=7)).isoformat()
        else:
            act,kind=(f'Поднять до {fmt(new)} ₽ (цель ОП {op_goal:g}%)' if op_goal is not None else f'Поднять до {r["now_pct"]+step:+.1f}% {lab} → {fmt(new)} ₽'),'up'
            pre='' if r['O']>=r['E']*0.8 else f'факт {r["O"]} против ожидания {r["E"]:.0f} — в пределах шума (порог {thr}); '
            hl='половинный шаг: ' + (f'израсходовано {r["spent"]*100:.0f}% бюджета артикула' if r['spent']>=YEL else f'портфель израсходовал {spent_tot*100:.0f}% лимита') + '; ' if half else ''
            note=pre+hl+f'шаг +{step:.1f} п.п., осталось {rem_steps} шагов до {END.strftime("%d.%m")}'
            if CP and CP.get('now'): note+=f' · CPO {CP["now"]} ₽' + (f' – половинный шаг ({CP["min"]:g}–{CP["max"]:g} ₽)' if cpo_half else f' – в норме (до {CP["min"]:g} ₽)')
            if sc_nopause and ((s.get('pause_until') and s['pause_until']>today_s) or (r['O']<=thr and r['E']>=3)): note+=' · пауза не действует: товар заканчивается, падение заказов здесь не проблема'; s['pause_until']=None
            if r.get('scarce'): note+=f' · дефицит: остаток на {r["scarce"]["days"]:.0f} дн. (порог {r["scarce"]["level"]}) – шаг усилен, цель артикула +{tgt:.0f}%'
            s['strikes']=0
                                             
                                                                                                      
                                                                                                     
                                                                                                      
                                                                                                                   
                                                                                                        
            lc=LOCO.get(k); cp=CAPS.get(k)
            cend=(f'{cp["end"][8:10]}.{cp["end"][5:7]}' if cp and cp.get('end') else '—') if cp else None
            crosses=bool(cp) and new>cp['cap']*1.003 and r['p_now']<=cp['cap']*1.003                                     
            if lc and crosses and k in LOCO_KEEP:
                act,kind='Держать — локомотив на границе акций','hold'
                note=(f'локомотив ({lc["share"]}% рекламы): по plan.json (loco_keep_promo) держим в акции «{cp["promo"]}» '
                      f'(проходная {fmt(cp["cap"])} ₽, до {cend}); подъём на {fmt(new-r["p_now"])} ₽ вывел бы из всех акций')
            elif lc and crosses:
                step0=step
                exit_pp=min(max(step0*EXIT_MULT,EXIT_MIN),EXIT_MAX)
                if half: exit_pp=exit_pp/2
                step=min(max(exit_pp,step0),max(gap,0.0))
                new=round(r['anchor']*(1+(r['now_pct']+step)/100))
                act=(f'Поднять до {fmt(new)} ₽ (цель ОП {op_goal:g}%) · выход из акций' if op_goal is not None else f'Поднять до {r["now_pct"]+step:+.1f}% {lab} → {fmt(new)} ₽ · выход из акций')
                note=(f'локомотив ({lc["share"]}% расхода на рекламу за 14 дн.): шаг выводит из всех идущих акций '
                      f'(проходная «{cp["promo"]}» {fmt(cp["cap"])} ₽, до {cend}) — ранжирование потеряем один раз, поэтому шаг увеличен '
                      f'до +{step:.1f} п.п. вместо +{step0:.1f} (удвоенный, в пределах {EXIT_MIN:g}–{EXIT_MAX:g} п.п.)' + (' (половинный из-за зоны бюджета)' if half else '') + f'; {note}')
                r['promo_exit']=True
            elif crosses:
                note+=f' · шаг выводит из акции «{cp["promo"]}» (проходная {fmt(cp["cap"])} ₽, до {cend})'
                r['promo_exit']=True
            elif lc and cp:
                if r['p_now']>cp['cap']*1.003: note+=f' · локомотив ({lc["share"]}% рекламы): уже вне всех идущих акций (проходная «{cp["promo"]}» {fmt(cp["cap"])} ₽)'
                else: note+=f' · локомотив ({lc["share"]}% рекламы): остаётся в акции «{cp["promo"]}» до {cend}, запас до проходной {fmt(cp["cap"]-new)} ₽'
            elif lc:
                note+=f' · локомотив ({lc["share"]}% расхода на рекламу): проходная цена акций неизвестна (нет выгрузки из Календаря акций)'
        if over and down_why and kind in ('pause','hold','done','wait') and r['now_pct']>tgt+0.5:
            note=(note or '')+f' · затоварен (остаток на {t_days:.0f} дн.), снижение не предлагаем: {down_why}'
        r['ad_warn']=None
        if TURN_ON and LOCO.get(k) and kind not in ('off','ctrl'):
            _sh=LOCO[k].get('share')
                                                                                                                                                
            if t_days is not None and t_days<=float(TURN.get('ad_warn_days',60)): r['ad_warn']=f'остаток на {t_days:.0f} дн. при {_sh}% рекламного бюджета – сократить рекламу или ускорить поставку'
        state['arts'][k]=s
        acts.append({**r,'act':act,'kind':kind,'note':note,'thr':thr,'step':round(step,1),
                     'own':(round(own*100,1) if own is not None else None),'tgt':tgt,'new_price':new})

                                                                                   
                                                                                       
                                                                                 
                                                                                    
                                                                                       
                                                                                     
    if FOLLOW:
        import re as _re2
        byname={a['a']:a for a in acts}
        followed=0
        for a in acts:
            m=_re2.fullmatch(r'(.+)-([12])',str(a['a']))
            if not m: continue
            o=byname.get(m.group(1))
            if not o: continue
            if a['a'] in CTRL: continue
            if a['kind'] in ('skip','off'): continue                                                                
            if o['a'] in CTRL:
                                                                                          
                                                                                       
                                                                        
                a['kind'],a['act'],a['new_price']='hold',f'Держать — {o["a"]} в контроле',round(a['p_now'])
                a['note']=(f'дубль контрольного {o["a"]}: пока по нему считается сезонность, цену '
                           f'дубля не двигаем ни вверх, ни вниз — иначе спрос перетечёт и индекс поедет')
                a['step']=0.0; followed+=1; continue
                                                                                           
            tgt_p=o['new_price'] if o['kind'] in ('up','back') else o['p_now']
            if tgt_p is None or not a.get('p_now'): continue
            tgt_p=round(tgt_p)
            gap=(a['p_now']/tgt_p-1)*100 if tgt_p else 0
            if abs(tgt_p-a['p_now'])<=max(2,a['p_now']*0.002):
                a['kind'],a['act'],a['new_price']='wait',f'Держать — цена как у {o["a"]}',round(a['p_now'])
                a['note']=f'дубль {o["a"]}: цена совпадает с оригиналом, отдельная лестница не нужна'
            elif tgt_p>a['p_now']:
                                                                                     
                a['kind'],a['act'],a['new_price']='follow',f'Ставить как {o["a"]} → {fmt(tgt_p)} ₽',tgt_p
                a['note']=(f'дубль {o["a"]} (тот же дизайн и размер): оригинал ушёл выше на '
                           f'{abs(gap):.1f}% — подтягиваем дубль за ним')
            elif gap>FOLLOW_GAP:
                a['kind'],a['act'],a['new_price']='follow',f'Ставить как {o["a"]} → {fmt(tgt_p)} ₽',tgt_p
                a['note']=(f'дубль {o["a"]} (тот же дизайн и размер): дороже оригинала на {gap:.1f}% '
                           f'при пороге {FOLLOW_GAP:.0f}% — опускаем к оригиналу')
            else:
                a['kind'],a['act'],a['new_price']='wait',f'Ждать {o["a"]}',round(a['p_now'])
                a['note']=(f'дубль {o["a"]}: дороже оригинала на {gap:.1f}%, это меньше порога '
                           f'{FOLLOW_GAP:.0f}% — оригинал догонит по лестнице, опускать цену незачем')
            a['step']=0.0
            followed+=1
    else:
        followed=0

    MERGE=bool(META.get('merge_glue', False))
    import re as _re
    grp=defaultdict(list)
    if MERGE:
        for r in acts:
            m=_re.match(r'^(.+)-\d+$',r['a'])
            if m and r.get('p_fact'): grp[(m.group(1),r['p_fact'])].append(r)
    PRIO=['back','pause','deep','ctrl','off','hold','done','wait','up']
    merged=0
    for (pref,pf),members in grp.items():
        if len(members)<2: continue
        kind=min((m['kind'] for m in members),key=lambda k:PRIO.index(k) if k in PRIO else 99)
        lead=min((m for m in members if m['kind']==kind),key=lambda m:m['new_price'])
        names=', '.join(sorted(m['a'] for m in members))
        lact,lnew,lstep,lnote=lead['act'],lead['new_price'],lead['step'],lead['note']
        for m in members:
            m['kind'],m['act'],m['new_price'],m['step']=kind,lact,lnew,lstep
            m['note']=f'общий ценник со склейкой ({names}) — решение по самому осторожному: {lnote}'
        merged+=1

                                                                                   
                                                                                            
                                                                                       
                                            
    ALIGN=[]
    if MERGE and price_now:
        known={str(r['a']) for r in rows}
        gp=defaultdict(dict)
        for k,v in price_now.items():
            m=_re.match(r'^(.+)-\d+$',str(k))
            if m: gp[m.group(1)][str(k)]=v
        for pref,mem in sorted(gp.items()):
            if len(mem)<2: continue
            if not any(a in known for a in mem): continue                             
            if pref in CTRL or any(a in CTRL for a in mem): continue                               
            if pref in EXCL or any(a in EXCL for a in mem): continue
            top=max(mem.values())
            for a,v in sorted(mem.items()):
                if v<top*0.998:
                    ALIGN.append({'a':a,'pref':pref,'from':round(v),'to':round(top),
                                  'ffull':full(v,a),'tfull':full(top,a),
                                  'gap':round((top/v-1)*100,1),
                                  'lead':sorted(x for x,y in mem.items() if y==top)[0]})

    order={'back':0,'pause':1,'up':2,'wait':3,'hold':4,'deep':5,'done':6,'ctrl':7,'off':8}
    acts.sort(key=lambda r:(order.get(r['kind'],9),-r['base']))
    TSUM=None
    if TURN_ON:
        _or=[r for r in acts if not re.search(r'-\d+$',str(r['a']))]; _tot=sum(r['q7'] for r in _or) or 1
        TSUM=[{'max_days':z.get('max_days'),'tgt':z['tgt'],'n':sum(1 for r in _or if r.get('turn') and r['turn']['zone']==z.get('max_days')),
               'share':round(sum(r['q7'] for r in _or if r.get('turn') and r['turn']['zone']==z.get('max_days'))/_tot*100)} for z in TZONES]
    state['meta'].update({'last_run':today_s,'flow_abs':round(flow_abs,4),'flow_price':round(flow_price,4),'season':round(season,4)})
    return acts, state, ALIGN, zone
