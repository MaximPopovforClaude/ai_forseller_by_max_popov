import { useEffect, useState } from "react";
import { http } from "./api";
import "./repricer.css";

type Strat = "growth"|"profit"|"orders";
const strategies:Record<Strat,string> = {growth:"Постепенное повышение",profit:"Целевая прибыль",orders:"План заказов"};
type Item = {strategy:Strat; enabled:boolean; control:boolean; anchor:number|null; min_price:number|null; per_day:number;
  stock_day:string|null; ff:number|null; inbound:number|null};
type Band = {from:number;to:number;dir:string;pct:number};
type Campaign = {start:string;end:string;target:number;margin:number;floor_pct:number;over_days:number;loco_share:number;
  loco_margin:number;drr_max:number;curve_min:number;follow:boolean;merge_glue?:boolean;keep_promo:boolean;season:number[];bands:Band[];
  upload_id?:number|null;promo_until?:string|null};
type Plan={slots:number[];shares:number[];last:number;day:string;expected:number|null;actual:number;fill:number|null;curve:string;base:number|null;forecast:number|null};
type Detail={next_check:string;base:number;discount:number;seller:number|null;new_base:number|null;new_seller:number|null;action:string;reason:string;
  gaps:string[];orders:number[];prices:number[];stock:number|null;plan?:Partial<Plan>;target_margin:number|null;
  promo?:{promo:string;cap:number};ad_share:number|null;turnover?:number|null;align?:{from:number;to:number}};
type Row={nm_id:number;settings:Item;id:number|null;current:boolean;day:string;details:Detail|null;status:string|null;wb_id:number|null};
type Product={nm_id:number;vendor_code:string;title:string};
type Board={products:Product[];rows:Row[];campaign:null|{settings:Campaign;calculated_at:string|null};defaults:Campaign;can_edit:boolean;
  why_not:string|null;uploads:{id:number;name:string}[]};
type Preview=Detail&{nonce:string;quote:number;nm:number;ack:boolean;type_price:boolean;high:number};
type History={heat:{day:string;slot:number;qty:number}[];quotes:{id:number;created_at:string;action:string;reason:string;seller:string;new_seller:string;status:string|null;wb_id:number|null}[];
  marks:{created_at:string;mark:string;note:string;until_day:string|null;own_price:number|null}[];visibility:{day:string;views:number;clicks:number;orders:number}[]};
const blank:Item={strategy:"growth",enabled:true,control:false,anchor:null,min_price:null,per_day:10,stock_day:null,ff:null,inbound:null};
const labels:Record<string,string>={dispatching:"Отправка требует сверки",sent:"Заявка принята WB",uncertain:"Результат неизвестен",applied:"Цена подтверждена WB",rejected:"WB отклонил заявку",done:"Поставил вручную",own:"Своя цена",skip:"Отложено"};
const fmt=(v:number|string|null|undefined)=>v==null?"—":Number(v).toLocaleString("ru-RU",{maximumFractionDigits:2});
const rub=(v:number|string|null|undefined)=>v==null?"—":fmt(v)+" ₽";
const time=(v:string)=>new Date(v).toLocaleString("ru-RU",{timeZone:"Europe/Moscow"});
function Num({label,value,set,step="any"}:{label:string;value:number|null;set:(v:number|null)=>void;step?:string}){
  return <label>{label}<input type="number" step={step} value={value??""} onChange={e=>set(e.target.value===""?null:e.target.valueAsNumber)}/></label>;
}
function CampaignForm({data,save}:{data:Board;save:(v:Campaign)=>void}){
  const [c,set]=useState({...data.defaults,...data.campaign?.settings});
  const [season,setSeason]=useState(c.season.join(" "));
  const [ladder,setLadder]=useState(c.bands.map(b=>[b.from,b.to,b.dir,b.pct].join(" ")).join("\n"));
  const fields=[["target","Цель роста цены, %"],["floor_pct","Допустимое падение заказов, %"],["margin","Целевая маржа, %"],
    ["over_days","Порог затоваривания, дней"],["loco_share","Доля рекламного расхода для локомотива, %"],["loco_margin","Маржа локомотива, %"],
    ["drr_max","Порог ДРР, %"],["curve_min","Заказы для своей кривой за 30 дней"]] as const;
  return <details className="acc-box" open={!data.campaign||undefined}><summary>Настройки кампании</summary>
    <form onSubmit={e=>{e.preventDefault();save({...c,season:season.trim()?season.trim().split(/\s+/).map(Number):[],
      bands:ladder.trim()?ladder.trim().split(/\n/).map(line=>{const [f,t,dir,p]=line.trim().split(/\s+/);return {from:+f,to:+t,dir,pct:+p};}):[]});}}>
      <fieldset disabled={!data.can_edit}><div className="rp-fields"><label>Начало<input type="date" required value={c.start} onChange={e=>set({...c,start:e.target.value})}/></label>
      <label>Окончание<input type="date" required value={c.end} onChange={e=>set({...c,end:e.target.value})}/></label>
      {fields.map(([key,label])=><Num key={key} label={label} value={c[key]} set={v=>set({...c,[key]:v})}/>)}
      <label>Коэффициенты с января по декабрь<input value={season} onChange={e=>setSeason(e.target.value)} placeholder="12 чисел через пробел"/></label>
      <label>Ограничение из Excel<select value={c.upload_id??""} onChange={e=>set({...c,upload_id:+e.target.value||null,promo_until:e.target.value?c.promo_until:null})}><option value="">Без файла</option>{data.uploads.map(u=><option key={u.id} value={u.id}>{u.name}</option>)}</select></label>
      {c.upload_id&&<label>Последний день акции<input required type="date" value={c.promo_until||""} onChange={e=>set({...c,promo_until:e.target.value})}/></label>}</div>
      <div className="rp-bar">{([["follow","Дубли следуют за оригиналом"],["merge_glue","Выравнивать цены в группе"],["keep_promo","Удерживать локомотив в акциях"]] as const).map(([k,l])=><label key={k}><input type="checkbox" checked={!!c[k]} onChange={e=>set({...c,[k]:e.target.checked})}/> {l}</label>)}</div>
      <details><summary>Шкала цены для плана заказов</summary><label>От и до (% плана), направление up / same / down, шаг (%). Каждый диапазон с новой строки. Пустое поле включает стандартную шкалу.<textarea rows={4} value={ladder} onChange={e=>setLadder(e.target.value)}/></label></details>
      <button>Сохранить кампанию</button></fieldset></form></details>;
}
function ItemForm({item,save,enabled}:{item:Item;save:(v:Item)=>void;enabled:boolean}){
  const [v,set]=useState(item);
  return <details className="acc-box"><summary>Стратегия и ограничения артикула</summary><fieldset disabled={!enabled}><div className="rp-fields">
    <label>Стратегия<select value={v.strategy} onChange={e=>set({...v,strategy:e.target.value as Strat})}>{Object.entries(strategies).map(([k,t])=><option key={k} value={k}>{t}</option>)}</select></label>
    <Num label="Базовая цена со скидкой, ₽" value={v.anchor} set={anchor=>set({...v,anchor})}/><Num label="Нижняя граница, ₽" value={v.min_price} set={min_price=>set({...v,min_price})}/>
    <Num label="План заказов в день, шт." value={v.per_day} set={n=>set({...v,per_day:n??1})}/>
    <Num label="На фулфилменте, шт." value={v.ff} set={ff=>set({...v,ff})}/><Num label="В пути на WB, шт." value={v.inbound} set={inbound=>set({...v,inbound})}/>
    <label>Дата остатков<input type="date" value={v.stock_day||""} onChange={e=>set({...v,stock_day:e.target.value||null})}/></label></div>
    <div className="rp-bar"><label><input type="checkbox" checked={v.enabled} onChange={e=>set({...v,enabled:e.target.checked})}/> Участвует в расчёте</label>
    <label><input type="checkbox" checked={v.control} onChange={e=>set({...v,control:e.target.checked})}/> Контрольный товар</label><button onClick={()=>save(v)}>Сохранить артикул</button></div></fieldset></details>;
}
function Plot({values,title}:{values:number[];title:string}){
  const max=Math.max(...values,1);
  return <div><b>{title}</b><div className="rp-plot">{values.map((v,i)=><i key={i} title={fmt(v)} style={{height:Math.max(1,v/max*48)}}/>)}</div></div>;
}
export function Repricer({shop,onSettings,onTab}:{shop:number;onSettings:()=>void;onTab:(tab:string,nm?:number)=>void}){
  const url='/api/shops/'+shop+'/repricer';
  const [data,setData]=useState<Board|null>(null),[err,error]=useState(""),[msg,message]=useState(""),[busy,work]=useState(false);
  const [page,setPage]=useState(0);
  const [nm,choose]=useState(0),[search,filter]=useState(""),[hist,setHist]=useState<History|null>(null),[version,bump]=useState(0);
  const [preview,setPreview]=useState<Preview|null>(null),[ack,confirmRisk]=useState(false),[typed,type]=useState("");
  const [checked,setChecked]=useState("");
  const [mark,setMark]=useState("done"),[note,setNote]=useState(""),[until,setUntil]=useState(""),[own,setOwn]=useState("");
  useEffect(()=>{let active=true;http.get<Board>(url).then(r=>{if(active){setData(r);choose(n=>n||r.rows[0]?.nm_id||r.products[0]?.nm_id||0);}}).catch(e=>{if(active)error(e.message);});return()=>{active=false;};},[url,version]);
  useEffect(()=>{let active=true;setHist(null);setPreview(null);setChecked("");confirmRisk(false);type("");setNote("");setOwn("");setUntil("");
    if(nm)http.get<History>(url+'/items/'+nm+'/history').then(r=>{if(active)setHist(r);}).catch(e=>{if(active)error(e.message);});return()=>{active=false;};},[url,nm,version]);
  async function act(task:()=>Promise<unknown>,ok:string){if(busy)return;work(true);error("");message("");try{await task();message(ok);bump(v=>v+1);}catch(e){error(String((e as Error).message));bump(v=>v+1);}finally{work(false);}}
  const row=data?.rows.find(r=>r.nm_id===nm),d=row?.details,prod=data?.products.find(p=>p.nm_id===nm);
  const candidates=(data?.products||[]).filter(p=>(p.nm_id+' '+p.vendor_code+' '+p.title).toLowerCase().includes(search.toLowerCase()));
  const selectedIds=new Set(candidates.map(p=>p.nm_id));
  const byId=new Map(data?.products.map(p=>[p.nm_id,p]));
  const matches=(data?.rows||[]).filter(r=>selectedIds.has(r.nm_id));
  const pageIndex=Math.min(page,Math.max(0,Math.ceil(matches.length/100)-1));
  const plan=d?.plan;const qs=url+'/quotes/'+row?.id;
  return <section className="acc-page rp"><h2>Репрайсер WB</h2><div className="rp-bar"><button onClick={onSettings}>Взаимодействия</button>
    <button onClick={()=>onTab("promo",nm)}>Акции и импорт Excel</button><button onClick={()=>onTab("comp_monitor",nm)}>Рынок</button>
    <button onClick={()=>onTab("query_heatmap",nm)}>Частотность запросов</button></div>{err&&<p role="alert" className="err">{err}</p>}{msg&&<p role="status">{msg}</p>}
    {!data?<p>Загружаю рекомендации…</p>:<fieldset disabled={busy}><CampaignForm key={JSON.stringify(data.campaign?.settings)} data={data} save={v=>act(()=>http.put(url+'/campaign',v),"Кампания сохранена")}/>
      <h3>Что делать сегодня</h3><div className="rp-bar"><input aria-label="Поиск артикула" value={search} onChange={e=>{filter(e.target.value);setPage(0);}} placeholder="Найти по артикулу или названию"/>
      <select aria-label="Артикул" value={nm} onChange={e=>choose(+e.target.value)}>{prod&&!candidates.some(p=>p.nm_id===nm)&&<option value={nm}>{prod.vendor_code} · {nm}</option>}{candidates.map(p=><option key={p.nm_id} value={p.nm_id}>{p.vendor_code} · {p.nm_id} · {p.title}</option>)}</select>
      <button disabled={!data.can_edit||!data.campaign} onClick={()=>act(()=>http.post(url+'/refresh'),"Рекомендации пересчитаны")}>Пересчитать предложения</button></div>
      {data.campaign?.calculated_at&&<p className="hint">Последний расчёт {time(data.campaign.calculated_at)} МСК</p>}
      {!!nm&&<ItemForm key={nm+JSON.stringify(row?.settings)} item={row?.settings||blank} enabled={data.can_edit&&!!data.campaign} save={v=>act(()=>http.put(url+'/items/'+nm,v),"Настройки артикула сохранены")}/>}
      {data.rows.length>0&&<details><summary>Предложения по магазину · {data.rows.length}</summary><table className="acc-t"><thead><tr><th>Товар</th><th>Стратегия</th><th>Действие</th><th>Цена, ₽</th></tr></thead><tbody>{matches.slice(pageIndex*100,pageIndex*100+100).map(r=><tr key={r.nm_id}><td><button onClick={()=>choose(r.nm_id)}>{byId.get(r.nm_id)?.vendor_code||r.nm_id}</button></td><td>{strategies[r.settings.strategy]}</td><td>{r.details?.action||"Ждёт расчёта"}</td><td>{fmt(r.details?.new_seller)}</td></tr>)}</tbody></table>{matches.length>100&&<div className="rp-bar"><button disabled={!pageIndex} onClick={()=>setPage(pageIndex-1)}>Назад</button>{pageIndex+1} / {Math.ceil(matches.length/100)}<button disabled={(pageIndex+1)*100>=matches.length} onClick={()=>setPage(pageIndex+1)}>Далее</button></div>}</details>}
      {!d?<p>{row?"Для артикула пока нет расчёта.":"Сохраните кампанию и добавьте товар через «Стратегия и ограничения артикула»."}</p>:<div className="acc-box"><h3>{prod?.vendor_code} · {d.action}</h3>
        <p>{rub(d.seller)} → <strong>{rub(d.new_seller)}</strong> со скидкой продавца, до СПП</p><p>{d.reason}</p>{d.next_check&&<p className="hint">Следующая проверка после {time(d.next_check)} МСК</p>}
        {!!d.gaps.length&&<ul>{d.gaps.map(g=><li key={g}>{g}</li>)}</ul>}
        <p className="hint">Остаток WB {fmt(d.stock)} шт. · Доля расхода рекламы {fmt(d.ad_share)} % · Целевая маржа {fmt(d.target_margin)} %</p>
        {d.promo&&<p>{d.promo.promo} · проходная цена {rub(d.promo.cap)}</p>}{d.align&&<p>Выравнивание цены в группе {rub(d.align.from)} → {rub(d.align.to)}</p>}
        {!!d.orders.length&&<div className="rp-fields"><Plot values={d.orders} title="Заказы за 45 полных дней"/><Plot values={d.prices} title="Цена до СПП, ₽"/></div>}
        {plan?.slots&&<div><b>План заказов за {plan.day}</b><p>{fmt(plan.actual)} из {fmt(plan.expected)} · {fmt(plan.fill)} % · Прогноз на день {fmt(plan.forecast)} шт. · Кривая по данным {plan.curve==='товар'?'товара':'магазина'}</p><div className="rp-slots">{plan.slots.map((n,i)=><div key={i} style={{background:i>(plan.last??-1)?undefined:'rgba(116,88,220,'+(0.13+(n/Math.max(...plan.slots!,1))*.55)+')'}}><small>{2*i}–{2*i+2}</small><b>{i<=(plan.last??-1)?n:"—"}</b></div>)}</div></div>}
        {row?.status&&<p>{labels[row.status]} {row.wb_id&&'№ '+row.wb_id}</p>}
        {data.why_not&&<p className="hint">{data.why_not}</p>}
        {data.can_edit&&!data.why_not&&d.new_base&&!row?.status&&<button disabled={!row?.current} onClick={async()=>{work(true);error("");try{setPreview(await http.post<Preview>(qs+'/preview'));}catch(e){error((e as Error).message);}finally{work(false);}}}>Проверить цену перед отправкой</button>}
        {preview&&preview.nm===nm&&preview.quote===row?.id&&<div className="rp-consent" role="group" aria-label="Подтверждение цены"><h3>Подтвердить цену для {prod?.vendor_code} · WB {nm}</h3>
          <p>До скидки {rub(preview.base)} → {rub(preview.new_base)}. Скидка {fmt(preview.discount)} %. После скидки {rub(preview.seller)} → <b>{rub(preview.new_seller)}</b>.</p>
          {preview.ack&&<label><input type="checkbox" checked={ack} onChange={e=>confirmRisk(e.target.checked)}/> Подтверждаю снижение относительно {rub(preview.high)} за сутки</label>}
          {preview.type_price&&<label>Введите итоговую цену после скидки<input inputMode="decimal" value={typed} onChange={e=>type(e.target.value)}/></label>}
          <div className="rp-bar"><button onClick={()=>setPreview(null)}>Отмена</button><button disabled={(preview.ack&&!ack)||(preview.type_price&&Number(typed.replace(",","."))!==preview.new_seller)} onClick={()=>{const p=preview;setPreview(null);act(async()=>{const r=await http.post<{status:string}>(url+'/submit',{quote:p.quote,nonce:p.nonce,nm:p.nm,base:p.base,new_base:p.new_base,discount:p.discount,confirmed:true,ack,typed_price:typed?typed.replace(",","."):null});if(r.status!=='sent')throw Error("WB не подтвердил приём. Проверьте историю заявки.");},"Заявка передана WB");}}>Подтвердить и отправить в WB</button></div></div>}
        {data.can_edit&&<details><summary>Отметка менеджера</summary><div className="rp-bar"><select value={mark} onChange={e=>setMark(e.target.value)}>{["done","own","skip"].map(k=><option key={k} value={k}>{labels[k]}</option>)}</select>
          {mark==="skip"&&<input aria-label="Отложить до" type="date" value={until} onChange={e=>setUntil(e.target.value)}/>}
          {mark==="own"&&<input aria-label="Своя цена" type="number" value={own} onChange={e=>setOwn(e.target.value)}/>}
          <input placeholder="Причина" value={note} onChange={e=>setNote(e.target.value)}/><button onClick={()=>act(()=>http.post(qs+'/mark',{mark,note,until_day:mark==='skip'?until:null,own_price:mark==='own'?Number(own):null}),"Отметка сохранена")}>Сохранить отметку</button></div></details>}</div>}
      {hist&&<details className="acc-box"><summary>История решений и видимость</summary>{hist.quotes.map(q=><p key={q.id}>{time(q.created_at)} · {q.action} · {rub(q.seller)} → {rub(q.new_seller)} {q.status&&labels[q.status]} {q.status&&data.can_edit&&<button onClick={async()=>{work(true);error("");try{const r=await http.post<{status:string;observed?:number|null}>(url+'/quotes/'+q.id+'/check');if(!q.wb_id)setChecked("Цена со скидкой в WB "+rub(r.observed)+". Номер заявки неизвестен.");else bump(v=>v+1);}catch(e){error((e as Error).message);}finally{work(false);}}}>Сверить с WB {q.wb_id&&"№ "+q.wb_id}</button>}</p>)}{hist.marks.map((m,i)=><p key={i}>{time(m.created_at)} · {labels[m.mark]} {m.own_price&&rub(m.own_price)} {m.until_day} {m.note}</p>)}
        {checked&&<p>{checked}</p>}<h4>Заказы по часам за 30 полных дней</h4>{hist.heat.length?<div className="rp-heat">{[...new Set(hist.heat.map(v=>v.day))].map(day=><div className="rp-heat-row" key={day}><span>{day}</span>{Array.from({length:12},(_,slot)=>{const n=hist.heat.find(v=>v.day===day&&v.slot===slot)?.qty;return <span key={slot} title={day+" · "+(2*slot)+"–"+(2*slot+2)+" ч"} style={{background:n?'rgba(122,93,218,'+Math.min(.8,.15+n/Math.max(1,...hist.heat.map(v=>v.qty))*.65)+')':undefined}}>{fmt(n)}</span>;})}</div>)}</div>:<p>Нет дневной истории заказов.</p>}
        <h4>Дневные точки входа</h4>{hist.visibility.length?<table className="acc-t"><thead><tr><th>День</th><th>Показы</th><th>Переходы</th><th>Заказы</th></tr></thead><tbody>{hist.visibility.map(v=><tr key={v.day}><td>{v.day}</td><td>{fmt(v.views)}</td><td>{fmt(v.clicks)}</td><td>{fmt(v.orders)}</td></tr>)}</tbody></table>:<p>Нет дневных отчётов за последние 30 дней по этому товару.</p>}</details>}
    </fieldset>}</section>;
}
