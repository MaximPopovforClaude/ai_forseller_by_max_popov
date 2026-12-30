import { useEffect, useMemo, useRef, useState } from "react";
import { api, http, type Article } from "./api";

type CRow = {
  cerebro_proceeds?: number | null; cerebro_saved?: boolean;
  vno_source?:"wildbox"|"saved"|"estimate"|"import"|null; avg_price?:number|null;
  cerebro_import?: boolean; imported_at?: string;
  report_state?:"loading"|"ready"|"missing"|"error";
  report_from?:string; report_to?:string; fetched_at?:string; other_period?:boolean; partial_update?:boolean; vno?:number|null;
  nm_id: number; mine: boolean; name: string | null; image: string | null; url: string; note: string | null; who: string | null; in_wildbox: boolean;
  proceeds: number | null; orders: number | null; price: number | null; old_price: number | null; discount: number | null; quantity: number | null;
  rating: number | null; reviews: number | null; reviews_diff: number | null; lost_proceeds: number | null; in_stock_percent: number | null;
  wh_avg_position: number | null; count_keywords: number | null; sales_percent: number | null; promos: { promo_name: string; end_date: string }[] | null;
};
type Cmp = { nm_id: number; vendor_code: string | null; period: number; date_from?:string; date_to?:string; period_notice?: string | null; rows: CRow[]; error: string | null; notes: string[] | null; pending?: boolean;
  ours: { orders: number | null; proceeds: number | null; proceeds_spp: number | null }; can_edit: boolean };
type Sug = Pick<CRow, "vno"|"vno_source"|"reviews_diff"|"avg_price"|"cerebro_proceeds"> & { id: number; name: string; image: string; proceeds: number; orders: number; price: number; rating: number; reviews: number; quantity: number; added: boolean };

const nf = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const n = (v: number | null | undefined) => (v == null ? "—" : nf.format(v));

type Props = { shop:number;from?:string;to?:string };
export function Competitors(props:Props) {
  return <Comparison key={props.shop} {...props}/>;
}

function WbArticle({id, url}: {id: number; url: string}) {
  const [state, setState] = useState<"idle"|"copying"|"done"|"error">("idle");
  useEffect(() => {
    if (state !== "done" && state !== "error") return;
    const timer = setTimeout(() => setState("idle"), state === "done" ? 1600 : 5000);
    return () => clearTimeout(timer);
  }, [state]);
  const copy = async () => {
    setState("copying");
    try {
      await navigator.clipboard.writeText(String(id));
      setState("done");
    } catch {
      setState("error");
    }
  };
  return <span className="comp-article">
    <a href={url} target="_blank" rel="noreferrer">{id}</a>
    <button type="button" className={"comp-copy "+state} onClick={copy} disabled={state==="copying"}
      aria-label="Скопировать артикул WB" title={state==="done"?"Скопировано":"Скопировать артикул WB"}>
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
        strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {state==="done"?<path d="m4 12 5 5L20 6"/>:<><rect x="8" y="8" width="13" height="13" rx="2"/><path d="M15 5V4a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h1"/></>}
      </svg>
    </button>
    <span role="status" className={state==="error"?"comp-copy-error":"comp-copy-notice"}>
      {state==="done"?"Скопировано":state==="error"?"Браузер не разрешил копирование. Выдели номер и скопируй вручную.":""}
    </span>
  </span>;
}

function vnoNote(r:Pick<CRow,"vno"|"vno_source"|"reviews_diff"|"avg_price"|"report_state">) {
  if(r.vno_source==="import")return "ВНО из таблицы Wildbox, которую добавил редактор";
  if(r.vno_source==="estimate")return "Расчёт по данным Wildbox за период · "+n(r.reviews_diff)+" новых отзывов × средняя цена "+nf1.format(r.avg_price!)+" ₽";
  if(r.vno_source==="saved")return "ВНО из предыдущего отчёта Wildbox за тот же период";
  if(r.vno!=null)return "ВНО из отчёта Wildbox";
  if(r.report_state==="loading")return "Ожидаем ответ Wildbox";
  return "Для ВНО нужны данные Wildbox о новых отзывах и средней цене за период или готовое значение ВНО.";
}

type ExtraRow = {nm_id:number; vno?:string; cerebro_proceeds?:string};

function pastedValues(raw:string, comparison:CRow[]) {
  const rows:ExtraRow[]=[];
  if(!raw.trim())return {rows, error:""};
  try {
    const [head,...lines]=raw.replace(/\r/g,"").split("\n").filter(x=>x.trim());
    const headers=head.split("\t").map(x=>x.toLowerCase().replace(/₽|руб\.?|[(),.]/gu," ").replace(/\s+/gu," ").trim());
    function column(names:string[]) {
      const positions=headers.flatMap((name,i)=>names.includes(name)?[i]:[]);
      if(positions.length>1)throw Error("Оставь один столбец «"+names[0]+"».");
      return positions[0]??-1;
    }
    const id=column(["артикул wb","артикул","wb_article","nm_id","артикул wildberries"]);
    const vno=column(["вно","vno","выручка на отзыв","выручка на отзыв вно"]);
    const cerebro=column(["выручка церебро","выручка cerebro","cerebro_proceeds","cerebro_revenue"]);
    const revenue=cerebro>=0?cerebro:column(["выручка","revenue","proceeds"]);
    if(id<0 || (vno<0 && revenue<0))throw Error("Скопируй заголовки вместе с данными. Нужен артикул WB и столбец ВНО или выручки.");
    const products=new Map(comparison.map(r=>[r.nm_id,r]));
    const used=new Set<number>();
    for (const [i,line] of lines.entries()) {
      const fields=line.split("\t");
      const sku=fields[id]?.trim();
      if(!/^\d{1,12}$/.test(sku) || fields.length!==headers.length)throw Error("Проверь артикул и число столбцов в строке "+(i+2)+".");
      const nm_id=Number(sku), current=products.get(nm_id);
      if(!current)throw Error("В сравнении нет артикула "+sku+". Оставь только нужные строки.");
      if(used.has(nm_id))throw Error("Артикул "+sku+" повторяется.");
      used.add(nm_id);
      function money(col:number) {
        const value=fields[col]?.trim();
        if(!value || /^[—–-]$/.test(value))return;
        if(!/^(?:\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[.,]\d{1,2})?(?:\s*₽)?$/.test(value))throw Error("Проверь сумму в строке "+(i+2)+".");
        return value.replace(/[\s₽]/g,"").replace(",",".");
      }
      const entry:ExtraRow={nm_id};
      if(current.other_period || current.vno==null || current.vno_source==="estimate" || current.vno_source==="import")entry.vno=money(vno);
      if(current.other_period || current.cerebro_proceeds==null || current.cerebro_import)entry.cerebro_proceeds=money(revenue);
      if(entry.vno!=null || entry.cerebro_proceeds!=null)rows.push(entry);
    }
    if(!rows.length)throw Error("В этих строках нет сумм, которыми можно дополнить отчёт.");
    return {rows,error:""};
  } catch(e) {
    return {rows:[],error:(e as Error).message};
  }
}

function WildboxPaste({shop,cmp,reload}:{shop:number;cmp:Cmp;reload:()=>void}) {
  const [raw,setRaw]=useState(""), [confirmed,setConfirmed]=useState(false);
  const [saving,setSaving]=useState(false), [error,setError]=useState("");
  const active=useRef(true);
  useEffect(()=>{active.current=true;return ()=>{active.current=false}},[]);
  const preview=useMemo(()=>pastedValues(raw,cmp.rows),[raw,cmp.rows]);
  const totals=preview.rows.filter(r=>r.cerebro_proceeds!=null).length;
  async function save(){
    if(saving || !confirmed || !preview.rows.length)return;
    setSaving(true);setError("");
    try {
      await http.post(`/api/shops/${shop}/competitors/${cmp.nm_id}/wildbox`,{
        date_from:cmp.date_from,date_to:cmp.date_to,confirmed,rows:preview.rows});
      if(active.current){setRaw("");setConfirmed(false);reload()}
    } catch(e){setError((e as Error).message)}
    finally{setSaving(false)}
  }
  return <details className="comp-import">
    <summary>Дополнить из таблицы Wildbox</summary>
    <div>Если API пропустил суммы, включи «Церебро» в Wildbox. Скопируй из Excel строки с заголовками «Артикул WB», «ВНО» и «Выручка». Можно вставить только один из двух показателей.</div>
    <textarea rows={3} maxLength={2000000} aria-label="Строки Wildbox" disabled={saving} value={raw}
      placeholder="Вставь строки с заголовками" onChange={e=>{setRaw(e.target.value); setConfirmed(false); setError("")}}/>
    {(preview.error||error)&&<div className="err" role="alert">{preview.error||error}</div>}
    {preview.rows.length>0&&<>
      <div>Строк с ВНО — {preview.rows.filter(r=>r.vno!=null).length}, с «Церебро» — {totals}. Повторная вставка заменит вручную добавленные суммы за те же даты. Готовые значения API сохранятся.</div>
      <label><input type="checkbox" checked={confirmed} disabled={saving} onChange={e=>setConfirmed(e.target.checked)}/> Отчёт за {cmp.date_from} — {cmp.date_to}{totals>0?" с включённым «Церебро»":""}</label>
      <button disabled={saving||!confirmed} onClick={save}>{saving?"Сохраняем…":"Сохранить суммы"}</button>
    </>}
  </details>;
}

function Comparison({shop,from,to}:Props) {
  const [arts, setArts] = useState<Article[]>([]);
  const [counts, setCounts] = useState<Record<number, number>>({});
  const [nm, setNm] = useState<number | null>(null);
  const [q, setQ] = useState("");
  const [period, setPeriod] = useState(from && to ? 0 : 30);
  const [cmp, setCmp] = useState<Cmp | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [sug, setSug] = useState<Sug[] | null>(null);
  const [sugBusy, setSugBusy] = useState(false);
  const [sugNote,setSugNote]=useState("");
  const sugSerial=useRef(0);
  const [add, setAdd] = useState("");
  const [err, setErr] = useState("");
  const loadCounts = () => http.get<{ nm_id: number; n: number }[]>(`/api/shops/${shop}/competitors`)
    .then((x) => setCounts(Object.fromEntries(x.map((r) => [r.nm_id, r.n])))).catch(() => undefined);
  useEffect(() => {
    let live = true;
    setNm(null); setCmp(null); setSug(null); setArts([]);
    api.articles(shop).then((a) => { if (!live) return; setArts(a); setNm((cur) => cur ?? a[0]?.nm_id ?? null); }).catch((e) => { if (live) setErr(e.message); });
    loadCounts();
    return () => { live = false; };
  }, [shop]);
  const serial=useRef(0);
  const load = () => {
    const req=++serial.current;
    if (!nm) return;
    setLoading(true); setLoadError("");
    http.get<Cmp>(`/api/shops/${shop}/competitors/${nm}?${period===0 && from && to?`date_from=${from}&date_to=${to}`:`period=${period}`}`).then(r=>{if(req===serial.current)setCmp(r)}).catch(e=>{if(req===serial.current)setLoadError(e.message)}).finally(()=>{if(req===serial.current)setLoading(false)});
  };
  useEffect(() => { setSug(null); setSugNote(""); setSugBusy(false); setErr(""); setCmp(null); load(); return ()=>{serial.current++;sugSerial.current++;}; }, [shop,nm,period,from,to]);
  useEffect(() => {    // Wildbox отвечает по очереди (1 запрос в 10 с) — данные грузятся фоном, переспрашиваем сами
    if (loading || !nm || (!cmp?.pending && !cmp?.error && !loadError)) return;
    // Start the next poll only after the previous response, even on slow networks.
    const id = setTimeout(load, loadError?30000:cmp?.pending?11000:300000);
    return () => clearTimeout(id);
  }, [loading,loadError,cmp,shop,nm,period,from,to]);   // eslint-disable-line react-hooks/exhaustive-deps
  const list = useMemo(() => {
    const ql = q.trim().toLowerCase();
    return arts.filter((a) => !ql || `${a.vendor_code} ${a.nm_id} ${a.title}`.toLowerCase().includes(ql))
      .sort((a, b) => (counts[b.nm_id] || 0) - (counts[a.nm_id] || 0) || b.orders_30d - a.orders_30d);
  }, [arts, q, counts]);
  const addIds = (ids: number[]) => {
    if (!nm || !ids.length) return;
    http.post(`/api/shops/${shop}/competitors/${nm}`, { comp_nm_ids: ids }).then(() => { setAdd(""); load(); loadCounts();
      setSug((s) => s && s.map((x) => (ids.includes(x.id) ? { ...x, added: true } : x))); }).catch((e) => setErr(e.message));
  };
  const parsed = [...add.matchAll(/(?:catalog\/)?(\d{5,12})/g)].map((m) => Number(m[1]));
  const mine = cmp?.rows.find((r) => r.mine);
  const ready=cmp?.rows.filter(r=>(r.in_wildbox||r.imported_at)&&!r.other_period).length??0;
  const competitors = cmp?.rows.filter(r=>!r.mine) ?? [];
  const vnoCount = competitors.filter(r=>!r.other_period && r.vno!=null).length;
  const cerebroCount = competitors.filter(r=>!r.other_period && r.cerebro_proceeds!=null).length;
  const waiting=cmp?.rows.filter(r=>r.report_state==="loading").length??0;
  const currentRows = cmp?.rows.filter(r=>!r.other_period) ?? [];
  const bestRevenue = Math.max(...currentRows.map(r=>r.cerebro_proceeds??-Infinity));
  const bestOrders = Math.max(...currentRows.map(r=>r.orders??-Infinity));
  return (
    <div className="comp">
      <div className="comp-side">
        <input className="q" placeholder="Наш артикул…" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="comp-list">
          {list.map((a) => (
            <button key={a.nm_id} className={"comp-art" + (a.nm_id === nm ? " on" : "")} onClick={() => setNm(a.nm_id)}>
              {a.photo && <img src={a.photo} className="thumb" alt="" loading="lazy" />}
              <span><b>{a.vendor_code}</b><span className="hint">{a.nm_id} · {a.orders_30d} зак./30 дн.</span></span>
              {counts[a.nm_id] ? <span className="badge">{counts[a.nm_id]}</span> : null}
            </button>
          ))}
        </div>
      </div>
      <div className="comp-main">
        <div className="board-bar">
          <b>{cmp?.vendor_code || nm}</b>
          <select value={period} onChange={(e) => setPeriod(Number(e.target.value))}>
            {from && to && <option value={0}>Выбранный период</option>}
            {[7, 14, 30, 60, 90].map((d) => <option key={d} value={d}>за {d} дней</option>)}
          </select>
          {cmp?.can_edit && <>
            <input className="q" placeholder="Добавить: артикулы или ссылки WB через пробел" value={add} onChange={(e) => setAdd(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && addIds(parsed)} />
            <button disabled={!parsed.length} onClick={() => addIds(parsed)}>+ Добавить {parsed.length > 1 ? `(${parsed.length})` : ""}</button>
            <button disabled={sugBusy} onClick={() => { if (!nm) return; const request=++sugSerial.current; setSugBusy(true);setSug(null);setSugNote("");
              http.get<{ rows: Sug[]; error: string | null; day?:string }>(`/api/shops/${shop}/competitors/${nm}/suggest`)
                .then(r=>{if(request!==sugSerial.current)return;setSug(r.error && !r.rows.length?null:r.rows);
                  setSugNote([r.day && "Полка WB за "+r.day,r.error].filter(Boolean).join(". "));})
                .catch(e=>{if(request===sugSerial.current)setSugNote(e.message);}).finally(()=>{if(request===sugSerial.current)setSugBusy(false);}); }}>
              {sugBusy ? "Ищу похожие…" : "🔍 Подобрать похожих"}</button>
          </>}
        </div>
        {err && <div className="err">{err}</div>}
        {loadError&&<div role="alert" className="err">{loadError} <button disabled={loading} onClick={load}>Повторить загрузку</button></div>}
        {cmp?.error && <div className="err">{cmp.error}</div>}
        {cmp?.period_notice && <div className="hint">{cmp.period_notice}</div>}
        {cmp&&cmp.period>0&&<div className="hint" role="status">За выбранный период есть данные по {ready} из {cmp.rows.length} карточек.
          {cmp.pending&&<> Ожидаем Wildbox{waiting?" по "+waiting+" карточкам":""}. Таблица обновится автоматически.</>}
          {cmp.rows.some(r=>r.other_period)&&" Под товарами с сохранёнными данными указан их фактический период."}
          {cmp.rows.some(r=>r.vno_source==="estimate")&&" ≈ ВНО рассчитана по данным Wildbox за период. Число новых отзывов умножено на среднюю цену."}
        </div>}
        {cmp && cmp.period>0 && competitors.length>0 && <div className="comp-coverage">
          <span>У конкурентов за период</span>
          <b>ВНО {vnoCount} из {competitors.length}</b>
          <b>Церебро {cerebroCount} из {competitors.length}</b>
          {!cmp.pending && cerebroCount<competitors.length && <span>«Режим не указан» означает, что Wildbox передал выручку без подтверждения «Церебро».</span>}
        </div>}
        {cmp?.can_edit&&cmp.date_from&&cmp.date_to&&cmp.rows.some(r=>r.other_period||r.vno==null||r.vno_source==="estimate"||r.cerebro_proceeds==null||r.imported_at)&&
          <WildboxPaste key={`${nm}-${cmp.date_from}-${cmp.date_to}`} shop={shop} cmp={cmp} reload={load}/>}
        {loading && !cmp && <div className="hint">Загружаем сравнение…</div>}
        {cmp && (
          <>
            <div className="board-wrap">
              <table className="board-t comp-t">
                <thead><tr>
                  <th></th><th>Карточка</th><th title="Выручка Wildbox с включённым режимом Церебро">Выручка, ₽<br/>Церебро</th><th title="Выручка на отзыв по данным Wildbox">ВНО, ₽</th><th>Заказы, шт</th><th>Цена, ₽</th><th>До скидки, ₽</th><th>Скидка</th><th>Остаток</th>
                  <th>Рейтинг</th><th>Отзывы</th><th>+ отзывов</th><th title="Оценка Wildbox: сколько недополучено из-за отсутствия остатка">Упущ. выручка</th>
                  <th>% дней в наличии</th><th title="Средняя позиция в поиске (меньше — выше)">Ср. позиция</th><th>Запросов</th><th>Акции</th><th></th>
                </tr></thead>
                <tbody>
                  {cmp.rows.map((r) => (
                    <tr key={r.nm_id} className={r.mine ? "mine" : ""}>
                      <td>{r.image && <img src={r.image} className="thumb big" alt="" loading="lazy" />}</td>
                      <td className="cname"><WbArticle id={r.nm_id} url={r.url}/>{r.mine && <span className="badge">наш</span>}
                        <div><span data-screen-field="productname">{(r.name || "").slice(0, 60)}</span></div>
                        {r.imported_at&&<div className="hint">Из таблицы Wildbox · {r.report_from} – {r.report_to}</div>}
                        {cmp.period>0&&!r.imported_at&&(!r.in_wildbox||r.report_state==="error"||r.report_state==="missing")&&
                          <div className="hint">{r.report_state==="error"||(!r.report_state&&cmp.error)?"Не удалось обновить отчёт":r.report_state==="loading"||(!r.report_state&&cmp.pending)?"Ждём ответ Wildbox":"В последнем отчёте Wildbox нет данных по артикулу"}</div>}
                        {r.other_period&&r.report_state==="loading"&&<div className="hint">Обновляем за выбранные даты…</div>}
                        {r.fetched_at&&<div className="hint">{r.other_period?"Сохранённый период":"Период отчёта"} · {r.report_from} – {r.report_to}<br/>Обновлено {new Date(r.fetched_at).toLocaleString("ru-RU",{timeZone:"Europe/Moscow"})} МСК{r.partial_update&&<><br/>Часть показателей с предыдущей загрузки за тот же период</>}</div>}
                        {r.note && <div className="hint">{r.note}</div>}</td>
                      <td className={"n" + (!r.other_period && r.cerebro_proceeds === bestRevenue ? " up" : "")}>
                        {r.cerebro_proceeds!=null ? <span title={r.cerebro_saved?"Церебро из предыдущей загрузки за тот же период":"Церебро · Wildbox"}>{n(r.cerebro_proceeds)}{r.cerebro_import&&<small className="comp-mode">Из таблицы</small>}</span>
                          : r.proceeds!=null ? <span className="comp-alt" title="Режим Церебро не подтверждён">{n(r.proceeds)}<small>Режим не указан</small></span> : "—"}
                      </td>
                      <td className="n" title={vnoNote(r)}>{r.vno_source==="estimate"?"≈ ":""}{n(r.vno)}{r.vno_source==="import"&&<small className="comp-mode">Из таблицы</small>}</td>
                      <td className={"n" + (!r.other_period && r.orders === bestOrders ? " up" : "")}>{n(r.orders)}</td>
                      <td className="n">{n(r.price)}</td><td className="n">{r.old_price ? n(r.old_price) : "—"}</td>
                      <td className="n">{r.discount == null ? "—" : nf.format(r.discount) + " %"}</td><td className="n">{n(r.quantity)}</td>
                      <td className="n">{r.rating == null ? "—" : nf1.format(r.rating)}</td><td className="n">{n(r.reviews)}</td>
                      <td className="n">{r.reviews_diff == null ? "—" : "+" + nf.format(r.reviews_diff)}</td>
                      <td className="n">{n(r.lost_proceeds)}</td><td className="n">{r.in_stock_percent == null ? "—" : nf.format(r.in_stock_percent) + " %"}</td>
                      <td className="n">{n(r.wh_avg_position)}</td><td className="n">{n(r.count_keywords)}</td>
                      <td className="promos">{(r.promos || []).slice(-2).map((p, i) => <span key={i} className="chip">{p.promo_name}</span>)}</td>
                      <td>{!r.mine && cmp.can_edit && <button className="link" title="Убрать из конкурентов"
                        onClick={() => http.del(`/api/shops/${shop}/competitors/${nm}/${r.nm_id}`).then(() => { load(); loadCounts(); })}>✕</button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {mine && cmp.period > 0 && (
              <div className="hint comp-ours">
                Наш артикул по данным API WB за те же {cmp.period} дн.: заказов <b>{n(cmp.ours.orders)}</b>, сумма заказов <b>{n(cmp.ours.proceeds)} ₽</b>
                {" "}(с учётом СПП {n(cmp.ours.proceeds_spp)} ₽). Цифры конкурентов — оценка Wildbox по витрине WB; сравнивайте их с оценкой Wildbox по нашему артикулу (строка «наш»).
              </div>
            )}
            {cmp.rows.length === 1 && !cmp.error && <div className="hint">Конкурентов пока нет — подберите похожих или добавьте по артикулу. Мониторинг их цены, остатка,
              рейтинга и продаж идёт раз в сутки (вкладка «МониторингКонкурентов» и утренняя сводка).</div>}
          </>
        )}
        {sugNote && <p role="status">{sugNote}</p>}
        {sug && (
          <div className="acc-box">
            <b>Похожие товары WB (выручка за 30 дней, Wildbox)</b>
            <table className="board-t comp-t"><thead><tr><th></th><th>Карточка</th><th>Выручка, ₽</th><th>ВНО, ₽</th>
              <th>Заказы</th><th>Цена</th><th>Рейтинг и отзывы</th><th>Остаток</th><th></th></tr></thead><tbody>
              {sug.map((s) => (
                <tr key={s.id}>
                  <td>{s.image && <img src={s.image} className="thumb big" alt="" loading="lazy" />}</td>
                  <td className="cname"><WbArticle id={s.id} url={`https://www.wildberries.ru/catalog/${s.id}/detail.aspx`}/><div><span data-screen-field="productname">{(s.name || "").slice(0, 70)}</span></div></td>
                  <td className="n">{n(s.cerebro_proceeds ?? s.proceeds)}{(s.cerebro_proceeds ?? s.proceeds)!=null && <small className="comp-mode">{s.cerebro_proceeds!=null?"Церебро":"Режим не указан"}</small>}</td>
                  <td className="n" title={vnoNote(s)}>{s.vno_source==="estimate"?"≈ ":""}{n(s.vno)}</td><td className="n">{n(s.orders)} шт</td><td className="n">{n(s.price)} ₽</td>
                  <td className="n">★ {s.rating ?? "—"} · {n(s.reviews)}</td><td className="n">ост. {n(s.quantity)}</td>
                  <td>{s.added ? <span className="hint">добавлен</span> : <button onClick={() => addIds([s.id])}>+ В конкуренты</button>}</td>
                </tr>
              ))}
            </tbody></table>
            {!sug.length && <div className="hint">Похожих не нашлось.</div>}
          </div>
        )}
      </div>
    </div>
  );
}
