import { useState } from "react";
import type { TabData } from "./api";
import { ActionEditor } from "./ActionsBoard";
import { chip, nf, type Act } from "./ActionDayCell";
import { DaySpark } from "./DaySpark";

type Day = { qty:number|null; amount:number|null; profit:number|null; expected:number; intervals:number; unknown:number;
  opening_items?:number; opening_missing?:number };
type Article = { product_id:number; product_code:string|null; sku:string|null; title:string|null; fbo:number|null; fbs:number|null;
  days:Record<string,Day>; events:Record<string,Act[]> };
const metrics = [
  ["qty","Заказы, шт.","шт.","#2f3fd8"], ["amount","Заказы, ₽","₽","#7c3aed"],
  ["profit","Маржа заказов, ₽","₽","#16a34a"],
] as const;
const value = (n:number|null|undefined) => n == null ? "—" : nf.format(n);

export function DetmirBoard({data, shop, me, canEdit, onSaved}:{
  data:TabData; shop:number; me:number; canEdit:boolean; onSaved:()=>void;
}) {
  const [query,setQuery] = useState("");
  const [onlyEvents,setOnlyEvents] = useState(false);
  const [showKey,setShowKey] = useState(true);
  const [showCharts,setShowCharts] = useState(false);
  const [page,setPage] = useState(0);
  const [picked,setPicked] = useState<number[]>([]);
  const [edit,setEdit] = useState<{ids:number[]; label:string; day:string; events:Act[]}|null>(null);
  const days = data.board_days || [], dates = data.chart_days || [], kinds = data.kinds || [];
  const kindMap = Object.fromEntries(kinds.map(kind=>[kind.key,kind]));
  const search = query.trim().toLowerCase();
  const articles = (data.rows as Article[]).filter(r=>
    (!onlyEvents || Object.keys(r.events).length>0) &&
    [r.product_id,r.product_code,r.sku,r.title].some(v=>String(v ?? "").toLowerCase().includes(search)));
  const current = Math.min(page, Math.max(0, Math.ceil(articles.length/50)-1));
  const selected = articles.filter(r=>picked.includes(r.product_id)).map(r=>r.product_id);
  const columns = new Map(data.columns.map(c=>[c.field,c.title]));
  function open(r:Article, day:string) {
    setEdit({ids:[r.product_id],label:r.product_code || String(r.product_id),day,events:r.events[day] || []});
  }
  return <div className="board">
    <div className="board-bar">
      <input className="q" placeholder="Поиск: артикул, название" value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}} />
      <label><input type="checkbox" checked={onlyEvents} onChange={e=>{setOnlyEvents(e.target.checked);setPage(0);}} /> только с действиями</label>
      <label><input type="checkbox" checked={showKey} onChange={e=>setShowKey(e.target.checked)} /> ключевые данные</label>
      <label><input type="checkbox" checked={showCharts} onChange={e=>setShowCharts(e.target.checked)} /> графики за 30 дней</label>
      {canEdit && selected.length>0 && days.length>0 && <button onClick={()=>setEdit({
        ids:selected,label:`Выбрано артикулов: ${selected.length}`,day:days[0],events:[]})}>
        + Действие для выбранных ({selected.length})</button>}
    </div>
    {articles.length>50 && <div className="board-bar">
      <span>Артикулы {current*50+1}–{Math.min(current*50+50,articles.length)} из {articles.length}</span>
      <button disabled={!current} onClick={()=>setPage(current-1)}>Предыдущие</button>
      <button disabled={(current+1)*50>=articles.length} onClick={()=>setPage(current+1)}>Следующие</button>
    </div>}
    <div className="hint">Вверху ячейки — оценка заказов в штуках. Звёздочка означает, что есть пропуски в замерах.</div>
    <div className="board-wrap"><table className="board-t">
      <thead><tr>
        <th className="sx c0">{canEdit && <input aria-label="Выбрать все артикулы по фильтру" type="checkbox"
          checked={!!articles.length && articles.length===selected.length}
          onChange={e=>setPicked(e.target.checked?articles.map(r=>r.product_id):[])} />}</th>
        <th className="sx c1">Артикул</th>{showKey && <th>Ключевые данные</th>}{showCharts && <th>Графики · 30 дней</th>}
        {days.map(d=><th key={d} className={"day"+(/сб|вс/.test(columns.get(d) || "")?" we":"")}>{columns.get(d)}</th>)}
      </tr></thead>
      <tbody>{articles.slice(current*50,current*50+50).map(r=><tr key={r.product_id} className={selected.includes(r.product_id)?"picked":""}>
        <td className="sx c0">{canEdit && <input type="checkbox" aria-label={`Выбрать артикул ${r.product_id}`}
          checked={picked.includes(r.product_id)} onChange={e=>setPicked(e.target.checked?[...picked,r.product_id]:picked.filter(id=>id!==r.product_id))} />}</td>
        <td className="sx c1"><b data-screen-field="vendor_code">{r.product_code || r.sku || r.product_id}</b>
          {r.sku && r.sku!==r.product_code && <div className="hint" data-screen-field="sku">{r.sku}</div>}
          <div className="hint"><span data-screen-field="nm_id">{r.product_id}</span> · <span data-screen-field="title">{r.title}</span></div></td>
        {showKey && <td><div className="action-key-grid">{([["Остаток FBO",r.fbo],["Остаток FBS",r.fbs]] as const).map(([label,n])=>
          <div key={label} className="action-key-item"><span>{label}</span><b>{value(n)}</b></div>)}</div></td>}
        {showCharts && <td><div className="action-sparks">{metrics.map(([key,label,unit,color])=><div className="action-spark" key={key}>
          <span>{label}</span><DaySpark label={label+" · оценка FBO"} dates={dates} vals={dates.map(d=>r.days[d]?.[key] ?? null)}
            unit={unit} color={color} w={150} h={26}/></div>)}</div></td>}
        {days.map(d=>{
          const cell=r.days[d],events=r.events[d] || [], canOpen=canEdit || events.length>0;
          const opening=!!cell?.opening_items;
          const partial=cell && ((!opening || cell.intervals>0) && cell.intervals<cell.expected || cell.unknown>0);
          return <td key={d} className={"day"+(canOpen?" click":"")} onClick={()=>canOpen && open(r,d)}
            tabIndex={canOpen?0:undefined} onKeyDown={e=>{if(canOpen && (e.key==="Enter" || e.key===" ")){e.preventDefault();open(r,d);}}}
            title={cell?(opening?`По начальному остатку. Позиций ${cell.opening_items}, без первого замера ${cell.opening_missing ?? 0}. `:"")+
              `Пар трёхчасовых замеров: ${cell.intervals} из ${cell.expected}.`:"Нет замеров за день"}>
            <div className="o">{value(cell?.qty)}{partial && cell.qty!=null?"*":""}</div>
            <div className="hint">Заказы, ₽ · {value(cell?.amount)}</div>
            <div className="hint">Маржа заказов, ₽ · {value(cell?.profit)}</div>
            {events.map(e=>chip(e,kindMap,d))}
          </td>;
        })}
      </tr>)}</tbody>
    </table></div>
    {!articles.length && <div className="hint">Нет артикулов по фильтру.</div>}
    {edit && <ActionEditor targets={edit.ids.map(nm=>({shop,nm}))} kinds={kinds} day0={edit.day} label={edit.label}
      existing={edit.events} me={me} readOnly={!canEdit} onClose={()=>setEdit(null)} onSaved={onSaved}/>}
  </div>;
}
