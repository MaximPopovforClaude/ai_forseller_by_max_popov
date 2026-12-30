import { BriefImport } from "./BriefImport";
import { useEffect, useRef, useState } from "react";
import { http } from "./api";

const fields = {goal:"Цель сцены",message:"Что поймёт покупатель",shot:"Что в кадре",action:"Действие",camera:"Камера",
  reference:"Исходники",transition:"Переход"};
type Scene = Record<keyof typeof fields,string> & { reference_id?:number|null; seconds:number; start:"cut"|"continue" };
type State = {revision:number; state?:string; stage?:string; problem?:string; clips:number[]; final:boolean; source_file?:number;
  total_seconds?:number; script_notes?:string; main?:boolean; funnel?:string[]; target?:number; quoted_credits?:number|null;
  brief?:string; analysis?:string; scenes?:Scene[]; cover_seconds?:number; model?:string; models:Record<string,string>; connected:boolean};
const modes = ["Подготовить ТЗ обложки","Оживить обложку","Оживить обложку и подготовить сценарий","Создать видео целиком"];
const fmt = (x:number) => x.toLocaleString("ru-RU",{maximumFractionDigits:4});

export function ProductVideo({url,shop,canEdit,ai,nm,sources}:{url:string;shop:number;canEdit:boolean;ai:boolean;nm:number|null;
  sources:{id:number;name:string}[]}) {
  const [s,setS] = useState<State|null>(null);
  const [model,setModel] = useState("kling3_0"), [seconds,setSeconds] = useState(5), [target,setTarget] = useState(1);
  const [total,setTotal] = useState(25);
  const [brief,setBrief] = useState(""), [scenes,setScenes] = useState<Scene[]>([]), [source,setSource] = useState("");
  const [err,setErr] = useState<{message:string; retry:"project"|"estimate"}|null>(null);
  const [pending,setPending] = useState<"project"|"estimate"|"action"|null>(null);
  const [quote,setQuote] = useState<{key:string;credits:number}|null>(null);
  const gate = useRef(false), live = useRef(true), serial = useRef(0);
  const [chosenStep,setStep]=useState<number|null>(null);
  const [notice,setNotice] = useState("");
  async function load(sync=false) {
    const id = ++serial.current;
    try {
      const r = await http.get<State>(url);
      if (!live.current || serial.current!==id) return;
      setS(r); setErr(null);
      if (sync || r.state==="running" || s?.state==="running" || r.state==="preparing" || s?.state==="preparing") {
        setBrief(r.brief || ""); setScenes(r.scenes || []);
        setTotal(r.total_seconds || ((r.scenes?.length??0)>0?(r.cover_seconds||5)+r.scenes!.reduce((n,x)=>n+x.seconds,0):25));
        setModel(r.model || "kling3_0"); setSeconds(r.cover_seconds || 5); setSource(!nm && sources.length===1 ? String(sources[0].id) : "");
        if (r.target && r.target>1 && (r.state==="preparing" || r.state==="quoted" || r.state==="error")) setTarget(r.target);
      }
    } catch(e) {
      if (live.current && serial.current===id) setErr({message:(e as Error).message,retry:"project"});
    }
  }
  useEffect(() => { live.current=true; void load(true); return () => {live.current=false; serial.current++;}; },[url]);
  useEffect(() => {
    if (s?.state!=="running" && s?.state!=="preparing") return;
    const tick=window.setInterval(() => {if (!document.hidden) void load();},4000);
    return () => clearInterval(tick);
  },[s?.state,url]);
  async function run(fn:()=>Promise<void>, kind:"project"|"estimate"|"action"="action") {
    if (gate.current) return;
    gate.current=true; setPending(kind); setErr(null);
    try { await fn(); } catch(e) {
      const error=e as Error & { status?:number };
      if(live.current) setErr({message:error.message,retry:kind==="estimate" && error.status!==409 ? "estimate" : "project"});
    }
    finally { gate.current=false; if(live.current) setPending(null); }
  }
  const refresh=()=>run(()=>load(true),"project");
  if (!s) return <div role="status">{err?.message || "Загружаю видеопроект…"} {err && <button onClick={refresh}>Обновить проект</button>}</div>;
  const options={revision:s.revision,model,cover_seconds:seconds,target,...(target===4?{total_seconds:Math.min(total,seconds+25)}:{})};
  const quoteKey=JSON.stringify([options,source]);
  const dirty = brief!==(s.brief || "") || JSON.stringify(scenes)!==JSON.stringify(s.scenes || []);
  const locked=pending!==null || s.state==="running" || s.state==="preparing", allowed=canEdit && ai;
  const storedPrice = s.state==="quoted" && target===s.target && model===s.model && seconds===s.cover_seconds
    && (target!==4 || options.total_seconds===s.total_seconds) && !source && typeof s.quoted_credits==="number" && Number.isFinite(s.quoted_credits) && s.quoted_credits>=0 ? s.quoted_credits : null;
  const price = quote?.key===quoteKey ? quote.credits : storedPrice;
  function clearEstimate() {
    setQuote(null);
    setErr(old=>old?.retry==="estimate"?null:old);
  }
  const estimate=()=>run(async()=>{
    setQuote(null);
    const r=await http.post<{credits:number}>(url+"/estimate",{...options,with_cover:true});
    if (typeof r.credits!=="number" || !Number.isFinite(r.credits) || r.credits<0)
      throw new Error("В ответе нет стоимости в кредитах.");
    if (live.current) setQuote({key:quoteKey,credits:r.credits});
  },"estimate");
  const setupChanged=s.brief && (seconds!==s.cover_seconds || model!==s.model);
  let stage = s.stage;
  if (s.state==="error" && quote?.key===quoteKey) stage = "Стоимость рассчитана";
  if (s.state === "done" && stage === "Готово") {
    if (s.final) stage = "Готово полное видео";
    else if (s.scenes?.length) stage = "Готов сценарий основной части";
    else if (s.clips.includes(0)) stage = "Готова видеообложка";
    else if (s.brief) stage = "Готово ТЗ обложки";
  }
  const start=()=>run(async()=>{
    if (target>1 && price===null) return;
    setQuote(null);
    await http.post(url+"/run",{...options,credit_limit:target===1?0:price,source:s.source_file?null:Number(source)||null});
    await load(true);
  });
  const prepare=()=>run(async()=>{
    setQuote(null);
    await http.post(url+"/prepare",{...options,source:s.source_file?null:Number(source)||null});
    await load(true);
  });
  const save=()=>run(async()=>{await http.put(url+"/draft",{revision:s.revision,brief,scenes}); setQuote(null); await load(true);});
  const projectStep=(path:string)=>run(async()=>{
    await http.post(url+path,{revision:s.revision});
    setNotice(path.startsWith("/library/")?"Сохранено в базе видео":"");
    await load(true);
  });
  const stages:[string,boolean][]=[
    ["ТЗ на обложку",!!s.brief],["Видеообложка",s.clips.includes(0)],["Цели и воронка",!!s.funnel?.length],
    ["ТЗ по сценам",!!s.scenes?.length],["Основное видео",!!s.main],["Итоговый ролик",s.final]
  ];
  const step = chosenStep ?? Math.max(0, stages.map(([,done])=>done).lastIndexOf(true));
  const activeIndex=stages.findIndex(([,done])=>!done);
  const stepLabel=(i:number,done:boolean)=>done?"Готово":i!==activeIndex?"Ожидает":
    s.state==="error"?"Остановлено":s.state==="running" || s.state==="preparing"?"В работе":"Ожидает";
  const saveClip=(kind:string)=>canEdit && <button disabled={locked || dirty} onClick={()=>projectStep("/library/"+kind)}>Сохранить в базу видео</button>;
  function sceneEdit(i:number,patch:Partial<Scene>) {setScenes(old=>old.map((x,j)=>j===i?{...x,...patch}:x));}
  const pickSource=()=>run(async()=>{await http.put(url+"/source",{revision:s.revision,file:Number(source)||null}); setQuote(null); await load(true);});
  return <section className="acc-box product-video">
    <h3>Видео для карточки</h3>
    <ol className="video-steps rnp-bar">{stages.map(([name,done],i)=><li key={name}><button aria-pressed={step===i} className={step===i?"on":""}
      onClick={()=>setStep(i)}>{name} <small>{stepLabel(i,done)}</small></button></li>)}</ol>
    {!stages[step][1] && <p className="hint">{stages[step][0]} · {stepLabel(step,false)}</p>}
    {step===0 && !s.brief && <p>Загрузите ТЗ обложки или выберите «Подготовить ТЗ» ниже.</p>}
    {notice && <p role="status">{notice}</p>}
    {err && <p className="err" role="alert">{err.message} {err.retry==="estimate"
      ? allowed && target>1 && s.connected && <button disabled={locked || dirty} onClick={estimate}>Повторить расчёт</button>
      : <button disabled={pending!==null} onClick={refresh}>Обновить проект</button>}</p>}
    {pending==="estimate" && <p role="status">Запрашиваю стоимость у Higgsfield…</p>}
    {pending==="project" && <p role="status">Обновляю проект…</p>}
    {stage && <p role="status"><b>{stage}</b> {s.problem && price===null && pending!=="estimate" && <span className="err">{s.problem}</span>}</p>}
    {s.source_file && <img className="video-cover" alt="Исходный первый слайд" src={'/api/shops/'+shop+'/visual_file/'+s.source_file+'?thumb=1'} />}
    {allowed && <fieldset disabled={locked}><legend>Обложка и модель</legend>
      <label>Исходный слайд <select value={source} onChange={e=>{clearEstimate();setSource(e.target.value);}}>
        <option value="">{nm?"Первый слайд карточки WB":"Выбрать исходник"}</option>
        {sources.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
      {s.source_file && <details><summary>Сменить обложку</summary>
        <p>Для выбранного выше исходника потребуется новое ТЗ и новые клипы.</p>
        <button disabled={!nm && !source} onClick={pickSource}>Начать с выбранной обложки</button></details>}
      <label>Модель Higgsfield <select value={model} onChange={e=>{clearEstimate();setModel(e.target.value);}}>
        {Object.entries(s.models).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select></label>
      <label>Длительность обложки <select value={seconds} onChange={e=>{clearEstimate();setSeconds(Number(e.target.value));}}>
        {[3,4,5].map(n=><option key={n} value={n}>{n} с</option>)}</select></label>
    </fieldset>}
    {setupChanged && <p>При запуске с новыми параметрами потребуется заново подготовить клипы и сценарий. При смене длительности сервис пересоберёт автоматически подготовленное ТЗ.</p>}
    {allowed && <fieldset disabled={locked || dirty}><legend>Загрузить своё ТЗ</legend>
      {(["cover","full"] as const).map(kind=><BriefImport key={kind} project={url.replace(/\/video$/,"")} label={kind==="cover"?"Видеообложка":"Полное видео"}
        disabled={locked||dirty} limit={5000} fail={e=>setErr({message:e.message,retry:"project"})} save={async text=>{
          await http.put(url+"/brief_file",{revision:s.revision,kind,text,cover_seconds:seconds});await load(true);
          setTarget(kind==="cover"?2:4);setStep(kind==="cover"?0:3);setNotice("ТЗ сохранено");
        }}/>)}
    </fieldset>}
    {step===3 && s.script_notes && <details><summary>Загруженное ТЗ основной части</summary><p style={{whiteSpace:"pre-wrap"}}>{s.script_notes}</p></details>}
    {step===0 && s.analysis && <p><b>Что на обложке</b><br/>{s.analysis}</p>}
    {step===0 && s.brief && <label className="video-draft">ТЗ на оживление
      <textarea value={brief} rows={5} readOnly={!allowed || locked} onChange={e=>setBrief(e.target.value)}/></label>}
    {step===1 && s.clips.includes(0) && <Clip url={url} slot="0" title="Видеообложка" rev={s.revision}/>}
    {step===1 && s.clips.includes(0) && <div>{saveClip("cover")} {allowed && !s.scenes?.length &&
      <button disabled={locked || dirty} onClick={()=>projectStep("/script")}>Подготовить только ТЗ полного видео</button>}</div>}
    {step===2 && !!s.funnel?.length && <details open><summary>Цели и воронка основной части</summary><ol>{s.funnel.map((g,i)=><li key={i}>{g}</li>)}</ol></details>}
    {step===3 && scenes.length>0 && <div><h4>ТЗ основной части · {seconds+scenes.reduce((n,x)=>n+x.seconds,0)} с вместе с обложкой</h4>
      {scenes.map((sc,i)=>{
        const begin=seconds+scenes.slice(0,i).reduce((n,x)=>n+x.seconds,0);
        return <details key={i}><summary>Сцена {i+1} · {begin}–{begin+sc.seconds} с · {sc.goal}</summary>
          <fieldset disabled={!allowed || locked}><label>Начало <select value={sc.start} onChange={e=>sceneEdit(i,{start:e.target.value as Scene["start"]})}>
            <option value="continue">Продолжение предыдущего кадра</option><option value="cut">Новый план товара</option></select></label>
            {sc.start==="cut" && <label>Первый кадр нового плана <select value={sc.reference_id || ""} onChange={e=>sceneEdit(i,{reference_id:Number(e.target.value)||null})}>
              <option value="">Обложка</option>{sources.map(f=><option key={f.id} value={f.id}>{f.name}</option>)}</select></label>}
            <label>Длительность <select value={sc.seconds} onChange={e=>sceneEdit(i,{seconds:Number(e.target.value)})}>
              {[2,3,4,5].map(n=><option key={n} value={n}>{n} с</option>)}</select></label>
            {(Object.keys(fields) as (keyof typeof fields)[]).map(k=><label className="video-draft" key={k}>{fields[k]}
              <textarea rows={2} value={sc[k]} onChange={e=>sceneEdit(i,{[k]:e.target.value})}/></label>)}</fieldset>
          {s.clips.includes(i+1) && <Clip url={url} slot={String(i+1)} title={'Сцена '+(i+1)} rev={s.revision}/>}
        </details>;
      })}</div>}
    {brief!==s.brief && s.clips.includes(0) && <p>После сохранения нового ТЗ обложки потребуется заново создать обложку и продолжение.</p>}
    {dirty && <button disabled={locked} onClick={save}>Сохранить изменения ТЗ</button>}
    {allowed && <fieldset disabled={locked || dirty}><legend>До какого этапа дойти</legend>
      <label>Результат <select value={target} onChange={e=>{clearEstimate();setTarget(Number(e.target.value));}}>
        {modes.map((m,i)=><option key={m} value={i+1}>{m}</option>)}</select></label>
      {target===4 && <label>Длительность вместе с обложкой <select value={Math.min(total,seconds+25)} onChange={e=>{clearEstimate();setTotal(+e.target.value);}}>
        {Array.from({length:seconds+1},(_,i)=>25+i).map(n=><option key={n} value={n}>{n} с</option>)}</select></label>}
      {target>1 && s.connected && <button onClick={()=>run(async()=>{
        await http.post(url+"/direct",{...options,source:s.source_file?null:Number(source)||null});await load(true);
      })} title="При запуске Higgsfield спишет кредиты за создание новых клипов">Создать без согласования цены</button>}
      {target===1?<button onClick={start}>Подготовить ТЗ</button>:!s.connected?<span>Подключи Higgsfield в настройках аккаунта.</span>:
        price!==null?<button className="pri" onClick={start}>Подтвердить запуск · до {fmt(price)} кредитов</button>:
        !s.brief?<><button onClick={prepare}>Подготовить обложку и рассчитать стоимость</button>
          <span className="hint">Сервис возьмёт первый кадр, составит ТЗ и передаст их в Higgsfield для расчёта. Создание начнётся после подтверждения цены.</span></>:
          <><button onClick={estimate}>Рассчитать стоимость</button>
            {s.source_file && !s.clips.includes(0) && seconds===s.cover_seconds &&
              <span className="hint">Для расчёта Higgsfield получит первый кадр и ТЗ обложки.</span>}</>}
    </fieldset>}
    {canEdit && !ai && <p>Подготовка видео доступна при подключённом ИИ магазина.</p>}
    {canEdit && s.clips.length===6 && (!s.main || !s.final) &&
      <button disabled={locked || dirty} onClick={()=>projectStep("/assemble")}>Собрать готовые сцены</button>}
    {step===4 && s.main && <><Clip url={url} slot="main" title="Основное видео" rev={s.revision}/>{saveClip("main")}</>}
    {step===5 && s.final && saveClip("final")}
    {step===5 && s.final && <Clip url={url} slot="final" title="Готовое видео" rev={s.revision}/>}
  </section>;
}
function Clip({url,slot,title,rev}:{url:string;slot:string;title:string;rev:number}) {
  const src=url+"/media/"+slot+"?v="+rev;
  return <div className="video-result"><b>{title}</b><video key={src} controls preload="none" src={src}/>
    <a href={src+"&download=true"} download>Скачать MP4</a></div>;
}
