import { useState } from "react";
import { http } from "./api";

export function BriefImport({project,label,limit,disabled,save,fail}:{project:string;label:string;limit:number;disabled:boolean;
  save:(text:string)=>Promise<void>;fail:(err:Error)=>void}) {
  const [link,setLink]=useState(""),[busy,setBusy]=useState(false);
  async function read(file?:File) {
    setBusy(true);
    try {
      if(file && file.size>4*limit) throw new Error("Файл ТЗ слишком большой");
      const text=file?await file.text():(await http.post<{text:string}>(project+"/brief_document",{url:link.trim()})).text;
      if(!text.trim()||text.length>limit)throw new Error("ТЗ должно содержать от 1 до "+limit+" знаков");
      await save(text); setLink("");
    }catch(e){fail(e as Error);}finally{setBusy(false);}
  }
  return <fieldset disabled={disabled||busy}><legend>{label}</legend><label>Файл ТЗ (.txt)
    <input aria-label={"Файл ТЗ "+label} type="file" accept=".txt,text/plain" onChange={e=>{const f=e.target.files?.[0];e.target.value="";if(f)void read(f);}}/></label>{" "}
    <label>Ссылка на Google Документ <input type="url" value={link} onChange={e=>setLink(e.target.value)} /></label>{" "}
    <button disabled={!link.trim()} onClick={()=>void read()}>{busy?"Загружаю…":"Загрузить по ссылке"}</button></fieldset>;
}
