import { useState } from "react";

export function ReviewPointsImport({shop,refresh}:{shop:number;refresh:()=>void}) {
  const [file,setFile]=useState<File|null>(null), [time,setTime]=useState(""), [msg,setMsg]=useState(""),[busy,setBusy]=useState(false);
  async function save() {
    if (!file || !time || busy) return;
    setBusy(true); setMsg("");
    try {
      const url='/api/shops/'+shop+'/review_points/import?observed_at='+encodeURIComponent(new Date(time).toISOString());
      const r=await fetch(url,{method:"POST",credentials:"same-origin",body:file});
      const info=await r.json();
      if (!r.ok) throw Error(info.detail || "Не удалось загрузить статусы.");
      setMsg("Артикулов в файле: "+info.rows+". Записано изменений: "+info.changes+"."); refresh();
    } catch(e) {setMsg((e as Error).message);}
    finally {setBusy(false);}
  }
  return <details><summary>Баллы за отзывы WB</summary>
    <p>Плагин считывает явный статус товара в открытой таблице кабинета WB. Также можно загрузить снимок в XLSX или CSV.</p>
    <p>Столбцы «Артикул WB» и «Баллы за отзывы». Укажи итог по всем акциям товара: «включены», «приостановлены» или «выключены».
      Первый снимок задаёт начало наблюдения.</p>
    <label>Время наблюдения (местное) <input type="datetime-local" value={time} onChange={e=>setTime(e.target.value)}/></label>
    <input aria-label="Снимок статусов баллов" type="file" accept=".xlsx,.csv" onChange={e=>setFile(e.target.files?.[0] || null)}/>
    <button disabled={busy || !file || !time} onClick={save}>{busy?"Загружаю…":"Загрузить статусы"}</button>
    {msg && <p role="status">{msg}</p>}</details>;
}
