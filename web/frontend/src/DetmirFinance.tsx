import { useEffect, useState } from "react";
import { http } from "./api";

type Row = Record<string, unknown>;
type Warehouse = { warehouse: string; qty: string; days_in_stock: string; turnover: string };
type Charges = { returns: string; return_reversal: string; tax: string; other: string; warehouses: Warehouse[] };
const centres = ["Бекасово","Урал","Юг"];
const emptyCharges: Charges = {returns:"",return_reversal:"",tax:"",other:"",warehouses:[]};
const fmt = new Intl.NumberFormat("ru-RU",{maximumFractionDigits:2});
const text = (v:unknown) => v == null ? "" : String(v);
const identity = (r:Row) => JSON.stringify([r.product_id,r.variant]);

export function DetmirOpeningStock({shop,onSave}:{shop:number;onSave:()=>void}) {
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  return <details className="acc-box">
    <summary>Загрузить начальный остаток FBO</summary>
    <p className="hint">На листе Excel «Начальный остаток» укажите столбцы «Дата остатка», «ID ДМ», «Код ДМ», «Артикул продавца» и «Остаток FBO, шт.». Дата в файле задаёт остаток на конец дня.</p>
    <label>Файл остатков <input type="file" accept=".xlsx" disabled={busy} onChange={async e=>{
      const file=e.target.files?.[0];
      e.target.value="";
      if(!file)return;
      setBusy(true);
      setMessage("Сверяю остатки с каталогом…");
      try {
        const reply=await fetch(`/api/shops/${shop}/detmir/stock/opening`,{method:"POST",body:file});
        const result=await reply.json();
        if(!reply.ok)throw Error(result.detail || "Ошибка загрузки остатков");
        const day=String(result.day).split("-").reverse().join(".");
        setMessage(`Остатки за ${day} сохранены. Позиций ${result.items}, всего ${result.units} шт.`);
        onSave();
      }catch(error){setMessage((error as Error).message);}finally{setBusy(false);}
    }}/></label>
    {message && <span role="status">{message}</span>}
  </details>;
}

function PriceImport({shop,onSave}:{shop:number;onSave:()=>void}) {
  const [day,setDay]=useState(()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Moscow"}).format(new Date()));
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  return <div className="row">
    <label>Цены действуют с <input type="date" value={day} disabled={busy} onChange={e=>setDay(e.target.value)}/></label>
    <label>Файл цен ДМ <input type="file" accept=".xlsx,.csv" disabled={busy || !day} onChange={async e=>{
      const file=e.target.files?.[0];
      e.target.value="";
      if(!file)return;
      setBusy(true);
      setMessage("Загружаю цены…");
      try {
        const query=new URLSearchParams({valid_from:day,name:file.name});
        const response=await fetch(`/api/shops/${shop}/detmir/prices/import?${query}`,{method:"POST",body:file});
        const result=await response.json();
        if(!response.ok)throw Error(result.detail || "Ошибка импорта");
        const missing=result.unknown ? ` Не удалось сопоставить строк: ${result.unknown}. ${result.unknown_list.join(", ")}` : "";
        setMessage(`Сохранено цен: ${result.updated}. Уже были такими на эту дату: ${result.same}.${missing}`);
        onSave();
      }catch(error){setMessage((error as Error).message);}finally{setBusy(false);}
    }}/></label>
    <span className="hint">Из шаблона скидок ДМ берём текущую розничную цену со скидкой. Она действует до следующей цены из файла.</span>
    {message && <span role="status">{message}</span>}
  </div>;
}

function DayCharges({shop,item,day,onSave}:{shop:number;item:Row;day:string;onSave:()=>void}) {
  const [values,setValues]=useState<Charges>(emptyCharges);
  const [ready,setReady]=useState(false);
  const [busy,setBusy]=useState(false);
  const [msg,setMsg]=useState("");
  useEffect(()=>{
    let active=true;
    const qs=new URLSearchParams({product_id:text(item.product_id),variant:text(item.variant),day});
    http.get<Charges|null>(`/api/shops/${shop}/detmir/charges?${qs}`).then(r=>{
      if(active){setValues(r??emptyCharges);setReady(true);}
    }).catch(e=>{if(active)setMsg(e.message);});
    return ()=>{active=false;};
  },[shop,item.product_id,item.variant,day]);
  const periods=(item.storage_periods || {}) as Record<string,number>;
  const numeric=(key:keyof Omit<Charges,"warehouses">,label:string)=> <label key={key}>{label} <input type="number" step={key==="returns"?"1":".01"}
    min={key==="returns"?0:undefined} required value={values[key]} onChange={e=>setValues({...values,[key]:e.target.value})}/></label>;
  return <form onSubmit={async e=>{
    e.preventDefault();setBusy(true);setMsg("");
    try {await http.put(`/api/shops/${shop}/detmir/charges`,{product_id:item.product_id,variant:item.variant,day,...values});
      setMsg("Расходы за день сохранены");onSave();
    }catch(error){setMsg((error as Error).message);}finally{setBusy(false);}
  }}>
    <p className="hint">Укажи подтверждённые расходы по этому размеру за день. Если расходов не было, введи 0. Сумма по возвратам — возвращённая выручка за вычетом восстановленной комиссии и себестоимости.</p>
    <fieldset disabled={!ready||busy}><div className="row">
      {numeric("returns","Возвраты, шт.")}{numeric("return_reversal","Сумма по возвратам, ₽")}{numeric("tax","Налог, ₽")}{numeric("other","Прочие расходы, ₽")}
    </div>
    <p>Остаток и оборачиваемость по РЦ</p>
    {centres.map(centre=>{
      const w=values.warehouses.find(r=>r.warehouse===centre);
      function update(key:keyof Warehouse,value:string){
        setValues({...values,warehouses:values.warehouses.map(r=>r.warehouse===centre?{...r,[key]:value}:r)});
      }
      return <div key={centre} className="row"><label><input type="checkbox" checked={!!w} onChange={()=>setValues({...values,warehouses:w?
        values.warehouses.filter(r=>r.warehouse!==centre):[...values.warehouses,{warehouse:centre,qty:"",days_in_stock:"",turnover:""}]})}/> {centre}</label>
        {w && ([["qty","Остаток, шт."],["days_in_stock","Дней на остатке"],["turnover","Оборачиваемость по отчёту ДМ, дней"]] as const).map(([k,label])=>
          <label key={k}>{label}{k==="turnover" && periods[centre] ? ` (за ${periods[centre]} дн.)` : ""} <input type="number" min="0" step={k==="turnover"?".001":"1"} required value={w[k]} onChange={e=>update(k,e.target.value)}/></label>)}</div>;
    })}
    <p className="hint">Отметь все РЦ с остатком. Если все три пусты, хранение за день составит 0 ₽.</p>
    <button>Сохранить сверку за день</button></fieldset>
    {msg && <span role="status">{msg}</span>}
  </form>;
}

export function DetmirFinance({shop,day,rows,online,canEdit,onSave}:{shop:number;day:string;rows:Row[];online:boolean;canEdit:boolean;onSave:()=>void}){
  const [id,setId]=useState("");
  const item=rows.find(r=>identity(r)===id) ?? (rows.length===1 ? rows[0] : undefined);
  const [trial,setTrial]=useState("");
  const [active,setActive]=useState<"tariff"|"charges"|"">("");
  const [paths,setPaths]=useState<string[]>([]);
  const [path,setPath]=useState("");
  const [group,setGroup]=useState("");
  const [kg,setKg]=useState("");
  const [litres,setLitres]=useState("");
  const [busy,setBusy]=useState(false);
  const [msg,setMsg]=useState("");
  const pid=item?.product_id,variant=item?.variant;
  useEffect(()=>{
    setTrial("");setPath(text(item?.path));setKg(item?.wb_weight_day ? "" : text(item?.kg));setLitres(item?.wb_size_day ? "" : text(item?.litres));setGroup(text(item?.item_group));setMsg("");
  },[pid,variant,item?.path,item?.kg,item?.litres,item?.item_group,item?.wb_weight_day,item?.wb_size_day]);
  useEffect(()=>{
    let live=true;
    if(active==="tariff") http.get<string[]>(`/api/shops/${shop}/detmir/tariffs?day=${day}&include_parents=true`).then(r=>{if(live)setPaths(r);}).catch(e=>{if(live)setMsg(e.message);});
    return ()=>{live=false;};
  },[shop,day,active]);
  const value=Number(trial || item?.price);
  const known=item && value>0 && [item.cost,item.commission,item.processing,item.delivery].every(v=>v!=null);
  const margin=known?value*(1-Number(item.commission))-Number(item.cost)-Number(item.processing)-Number(item.delivery):null;
  return <div className="acc-box">
    <div className="row"><label>Товар и размер <select value={item?identity(item):""} onChange={e=>setId(e.target.value)}>
      <option value="">Выберите товар</option>{rows.map(r=><option key={identity(r)} value={identity(r)}>{text(r.article)} · {text(r.title)} {text(r.variant)}</option>)}
    </select></label>
    {online && item && <><label>Расчётная цена со скидкой, ₽ <input type="number" min=".01" step=".01" placeholder={text(item.price)} value={trial} onChange={e=>setTrial(e.target.value)}/></label>
      <span>{margin===null?"Для маржи нужны цена, себестоимость и тариф товара.":`Маржа ${fmt.format(margin)} ₽ · ${fmt.format(100*margin/value)} %`}</span></>}
    {canEdit && item && <><button onClick={()=>setActive(active==="tariff"?"":"tariff")}>Тариф товара</button>
      {!online && <button onClick={()=>setActive(active==="charges"?"":"charges")}>Сверить расходы за день</button>}</>}
    </div>
    {canEdit && online && <PriceImport key={shop} shop={shop} onSave={onSave}/>}
    {canEdit && item && active==="tariff" && <form className="row" onSubmit={async e=>{
      e.preventDefault();setBusy(true);setMsg("");
      try{await http.put(`/api/shops/${shop}/detmir/profile`,{product_id:pid,variant,day,path,item_group:group,kg:kg || null,litres:litres || null});
        setMsg("Тариф товара сохранён");onSave();}catch(error){setMsg((error as Error).message);}finally{setBusy(false);}
    }}>
      <label>Категория / отдел / подотдел <input list="dm-tariff-paths" required value={path} onChange={e=>setPath(e.target.value)}/></label>
      <datalist id="dm-tariff-paths">{paths.map(p=><option key={p} value={p}/>)}</datalist>
      <label>Группа льготного хранения <input value={group} onChange={e=>setGroup(e.target.value)}/></label>
      <label>Вес, кг <input type="number" min=".0001" step=".0001" placeholder={item.wb_weight_day ? text(item.kg)+" из WB" : undefined} value={kg} onChange={e=>setKg(e.target.value)}/></label>
      <label>Объём, л <input type="number" min=".0001" step=".0001" placeholder={item.wb_size_day ? text(item.litres)+" из WB" : undefined} value={litres} onChange={e=>setLitres(e.target.value)}/></label>
      <button disabled={busy || !paths.includes(path)}>Сохранить с {day}</button>
    </form>}
    {canEdit && item && active==="charges" && <DayCharges key={identity(item)+day} shop={shop} item={item} day={day} onSave={onSave}/>}
    {msg && <span role="status">{msg}</span>}
  </div>;
}
