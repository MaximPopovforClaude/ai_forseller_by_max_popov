import { useEffect, useState } from "react";
import { http } from "./api";

type Item = { product_id:number; variant:string; title:string; product_code:string|null; sku:string|null; cost:number|null; expenses:number|null };
type Props = { shop:number; selected:string; costs:boolean; onSave:()=>void };

export function DetmirEntry({shop, selected, costs, onSave}:Props) {
  const [open, setOpen] = useState(false);
  const [day, setDay] = useState(() => new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Moscow"}).format(new Date()));
  const [items,setItems] = useState<Item[]>([]);
  const [index,setIndex] = useState("");
  const [cost,setCost] = useState("");
  const [expenses,setExpenses] = useState("");
  const [note,setNote] = useState("");
  const [message,setMessage] = useState("");
  const [busy,setBusy] = useState(false);
  const item = index !== "" ? items[Number(index)] : undefined;
  useEffect(()=>{
    let active=true;
    setItems([]); setIndex("");
    if(open && day) {
      http.get<Item[]>(`/api/shops/${shop}/detmir/items?day=${day}`).then(all=>{
        if(!active) return;
        const ids = new Set(selected.split(",").filter(Boolean).map(Number));
        const seen = new Set<number>();
        const rows=all.filter(row=>{
          if(ids.size && !ids.has(row.product_id) || !costs && seen.has(row.product_id)) return false;
          seen.add(row.product_id); return true;
        });
        setItems(rows); if(rows.length===1) setIndex("0");
        if(!rows.length) setMessage("В выбранном каталоге нет товаров.");
      }).catch(e=>{if(active) setMessage(e.message);});
    }
    return ()=>{active=false;};
  },[open,day,selected,shop,costs]);
  useEffect(()=>{
    setCost(item?.cost==null?"":String(item.cost));
    setExpenses(item?.expenses==null?"":String(item.expenses));
  },[item]);
  if(!open) return <div className="row"><button onClick={()=>{setOpen(true);setMessage("");}}>{costs?"Указать себестоимость и расходы":"Добавить действие"}</button>{message}</div>;
  async function save(){
    if(!item || !day) return;
    setBusy(true);setMessage("");
    try {
      if(costs) await http.put(`/api/shops/${shop}/detmir/cost`,{product_id:item.product_id,variant:item.variant,
        valid_from:day,cost,expenses:expenses===""?null:expenses});
      else await http.post(`/api/shops/${shop}/actions`,{day,nm_ids:[item.product_id],items:[{kind:"custom:Заметка",note:note.trim()}]});
      setNote("");setOpen(false);setMessage("Сохранено");onSave();
    } catch(e){setMessage((e as Error).message);} finally{setBusy(false);}
  }
  return <form className="row" onSubmit={e=>{e.preventDefault();void save();}}>
    <label>{costs?"Действует с ":"Дата действия "}<input type="date" required value={day} disabled={busy} onChange={e=>setDay(e.target.value)}/></label>
    <select aria-label="Товар" required value={index} disabled={busy} onChange={e=>setIndex(e.target.value)}>
      <option value="">Выберите товар</option>
      {items.map((r,i)=><option key={i} value={String(i)}>{r.title} · {costs?(r.sku || r.product_code || r.product_id):r.product_id}{costs && r.variant?" · "+r.variant:""}</option>)}
    </select>
    {costs ? <>
      <label>Себестоимость, ₽/шт. <input type="number" step=".01" min="0" required value={cost} disabled={busy} onChange={e=>setCost(e.target.value)}/></label>
      <label>Расходы для сравнения по прежнему расчёту, ₽/шт. <input type="number" step=".01" min="0" placeholder="Если известны" value={expenses} disabled={busy} onChange={e=>setExpenses(e.target.value)}/></label>
    </>:<input aria-label="Действие" placeholder="Что сделали с товаром?" required maxLength={500} value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/>}
    <button disabled={busy || !item || (!costs && !note.trim())}>Сохранить</button>
    <button type="button" disabled={busy} onClick={()=>{setOpen(false);setMessage("");}}>Закрыть</button>
    {message && <span role="status">{message}</span>}
  </form>;
}
