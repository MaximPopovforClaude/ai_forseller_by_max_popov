import { DaySpark } from "./DaySpark";
import { useEntryActions } from "./EntryActions";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import ReactECharts from "echarts-for-react";
import { http } from "./api";
import { EntryViews, type View } from "./EntryViews";
import { partialValue, PARTIAL_NOTE } from "./entryCompleteness";
import { changeCell, declineThreshold, growthThreshold, singleToZero } from "./entryGrowth";

const SVG_CHART = { renderer: "svg" as const };

/** Точки входа WB (отчёт из ЛК — загружает пользователь): откуда приходят в карточки и как меняется каждая точка входа по периодам. */
type M = { partial?: string[]; views: number | null; clicks: number | null; carts: number | null; orders: number | null; ctr: number | null; conv_cart: number | null; conv_order: number | null; share?: number | null };
type Per = { id: string; d_from: string; d_to: string; n_days?: number };
type Rep = { id: number; d_from: string; d_to: string; file_name: string | null; uploaded_at: string; who: string | null };
type Mode = "reports" | "days" | "weeks";
type Pt = { section: string; point: string; cells: Record<string, M> };
type AdKey = "total" | "search" | "rest" | "organic" | `search_${"cpm" | "cpc" | "unknown"}` | `rest_${"cpm" | "cpc" | "unknown"}`;
type Data = { reports: Rep[]; periods: Per[]; points: Pt[]; total?: Record<string, M>; articles: { nm_id: number; vendor_code: string | null; title: string | null; clicks: number }[];
  can_edit: boolean; has_daily?: boolean; ad_note?: string; ads?: Record<string, Partial<Record<AdKey, M>> & { unknown_payment?: boolean }> };

const METRICS: [keyof M, string, "n" | "p"][] = [
  ["views", "Показы", "n"], ["clicks", "Переходы в карточку", "n"], ["ctr", "CTR", "p"], ["carts", "Добавления в корзину", "n"],
  ["conv_cart", "Конверсия в корзину", "p"], ["orders", "Заказы", "n"], ["conv_order", "Конверсия в заказ", "p"], ["share", "Доля переходов", "p"],
];
const nf = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const dd = (s: string) => `${s.slice(8, 10)}.${s.slice(5, 7)}`;
const days = (p: Per) => p.n_days ?? Math.round((new Date(p.d_to).getTime() - new Date(p.d_from).getTime()) / 86400000) + 1;

export function EntryPoints({ shop, nm, staff = "", hideChg = false, enablePin = true, enableGrowth = true }: { shop: number; nm: string; staff?: string; hideChg?: boolean; enablePin?: boolean; enableGrowth?: boolean }) {
  const [view, setView] = useState<View | "detail">(() => { try { return (localStorage.getItem("entry_view") as View) || "funnel"; } catch { return "funnel"; } });
  const [pinPoints, setPinPoints] = useState(() => { try { return localStorage.getItem("entry_pin_points") === "1"; } catch { return false; } });
  const pin = () => setPinPoints(value => { const next = !value; try { localStorage.setItem("entry_pin_points", next ? "1" : "0"); } catch { /* no storage */ } return next; });
  const [growthOn, setGrowthOn] = useState(() => { try { return localStorage.getItem("entry_growth_on") !== "0"; } catch { return true; } });
  const [growthText, setGrowthText] = useState(() => { try { return String(growthThreshold(localStorage.getItem("entry_growth_threshold")) ?? 300); } catch { return "300"; } });
  const threshold = growthThreshold(growthText);
  const growth = enableGrowth && growthOn ? threshold : null;
  const setGrowth = (on: boolean) => { setGrowthOn(on); try { localStorage.setItem("entry_growth_on", on ? "1" : "0"); } catch { /* no storage */ } };
  const setThreshold = (value: string) => { setGrowthText(value); if (growthThreshold(value) != null) { try { localStorage.setItem("entry_growth_threshold", value); } catch { /* no storage */ } } };
  const [declineOn, setDeclineOn] = useState(() => { try { return localStorage.getItem("entry_decline_on") !== "0"; } catch { return true; } });
  const [declineText, setDeclineText] = useState(() => { try { return String(declineThreshold(localStorage.getItem("entry_decline_threshold")) ?? 30); } catch { return "30"; } });
  const dropThreshold = declineThreshold(declineText);
  const decline = enableGrowth && declineOn ? dropThreshold : null;
  const setDecline = (on: boolean) => { setDeclineOn(on); try { localStorage.setItem("entry_decline_on", on ? "1" : "0"); } catch { /* no storage */ } };
  const setDropThreshold = (value: string) => { setDeclineText(value); if (declineThreshold(value) != null) { try { localStorage.setItem("entry_decline_threshold", value); } catch { /* no storage */ } } };
  const [gradient, setGradient] = useState(() => { try { return localStorage.getItem("entry_gradient") === "1"; } catch { return false; } });
  const setGradientOn = (on: boolean) => { setGradient(on); try { localStorage.setItem("entry_gradient", on ? "1" : "0"); } catch { /* no storage */ } };
  const pickView = (v: View | "detail") => { setView(v); try { localStorage.setItem("entry_view", v); } catch { /* */ } };
  const tabs = <div className="rnp-bar entry-tabs">
    {([["funnel", "Воронка артикулов"], ["sources", "Источники трафика"], ["sources_days", "Источники трафика по дням"], ["detail", "Точки входа подробно"]] as const)
      .map(([v, t]) => <button key={v} className={view === v ? "on" : ""} onClick={() => pickView(v)}>{t}</button>)}
    {enablePin && view !== "funnel" && <button className={pinPoints ? "on" : ""} aria-pressed={pinPoints} onClick={pin}>📌 {pinPoints ? "Открепить" : "Закрепить"} точки входа</button>}
  </div>;
  const growthSettings = enableGrowth && view !== "sources" && <div className="rnp-bar entry-growth-settings">
    <label className="chk" title="Рост на 300 % — например, со 100 до 400. Для CTR и конверсий тоже сравнивается относительный рост, не разница в процентных пунктах.">
      <input type="checkbox" checked={growthOn} onChange={e => setGrowth(e.target.checked)} /> Подсвечивать рост зелёным от
    </label>
    <input type="number" min="0" step="any" aria-label="Порог роста, %" aria-invalid={threshold == null}
      value={growthText} disabled={!growthOn} onChange={e => setThreshold(e.target.value)} /> %
    {growthOn && threshold == null && <span className="entry-growth-error" role="alert">Для роста укажите процент больше 0.</span>}
    <label className="chk" title="Падение больше 30 % — например, со 100 до 69. Ровно 30 % не подсвечивается. CTR и конверсии сравниваются в относительных процентах.">
      <input type="checkbox" checked={declineOn} onChange={e => setDecline(e.target.checked)} /> Подсвечивать падение красным больше
    </label>
    <input type="number" min="0" max="100" step="any" aria-label="Порог падения, %" aria-invalid={dropThreshold == null}
      value={declineText} disabled={!declineOn} onChange={e => setDropThreshold(e.target.value)} /> %
    {declineOn && dropThreshold == null && <span className="entry-growth-error" role="alert">Для падения укажите процент больше 0 и не больше 100.</span>}
    <label className="chk" title="Чем сильнее изменение, тем темнее заливка. Заданные пороги сохраняются.">
      <input type="checkbox" checked={gradient} onChange={e => setGradientOn(e.target.checked)} /> Градиентная заливка
    </label>
    <span className="hint">К предыдущему периоду. При нулевом прошлом значении, пропуске или падении 1 → 0 подсветки нет. Другие падения до нуля учитываются.</span>
  </div>;
  if (view !== "detail") return <div className="entry">{tabs}{growthSettings}<EntryViews shop={shop} nm={nm} staff={staff} view={view} pinPoints={enablePin && pinPoints} growth={growth} decline={decline} gradient={gradient} /></div>;
  return <div className="entry">{tabs}{growthSettings}<EntryDetail key={shop} shop={shop} nm={nm} staff={staff} hideChg={hideChg} pinPoints={enablePin && pinPoints} growth={growth} decline={decline} gradient={gradient} /></div>;
}

type DashboardHistory = { days: string[]; series: Record<string, (number | null)[]> };
const dashboardMetrics = [
  ["orders", "Заказы", "шт.", "#4155df"], ["buyouts", "Выкупы", "шт.", "#d97706"],
  ["price_before_spp", "Цена до СПП", "₽", "#287da6"], ["price_spp", "Цена с СПП", "₽", "#9062df"], ["ads", "Рекламный бюджет", "₽", "#dc2626"],
  ["profit", "Расчётная прибыль", "₽", "#16a34a"], ["krrr", "КЭМ", "%", "#0891b2"],
];
function DashboardGraphs({ url }: { url: string }) {
  const [history, setHistory] = useState<DashboardHistory | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    http.get<DashboardHistory>(url).then(r => { if (live) setHistory(r); })
      .catch(e => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [url]);
  if (!history) return <div className="hint" role="status">{error || "Загрузка графиков…"}</div>;
  return <section className="entry-dashboard-charts" aria-label="Графики дашбордов">
    <small className="hint">{dd(history.days[0])} – {dd(history.days[history.days.length-1])}</small>
    {dashboardMetrics.map(([key, label, unit, color]) => <div key={key}><span>{label}, {unit}</span>
      <DaySpark label={label} unit={unit} dates={history.days} vals={history.series[key] ?? history.days.map(() => null)} color={color}
        kind={key === "krrr" || key === "price_spp" || key === "price_before_spp" ? "line" : "bar"} w={225} h={34} /></div>)}
  </section>;
}

function EntryDetail({ shop, nm, staff = "", hideChg = false, pinPoints = false, growth = null, decline = null, gradient = false }: { shop: number; nm: string; staff?: string; hideChg?: boolean; pinPoints?: boolean; growth?: number | null; decline?: number | null; gradient?: boolean }) {
  const [showChart, setShowChart] = useState(() => { try { return localStorage.getItem("entry_chart") !== "0"; } catch { return true; } });
  const [loaded, setLoaded] = useState<{ key: string; data: Data } | null>(null);
  const [mode, setMode] = useState<Mode>(() => { try { return (localStorage.getItem("entry_mode") as Mode) || "days"; } catch { return "days"; } });
  const [pick, setPick] = useState<number[]>([]);         // режим «отчёты»: выбранные для сравнения
  const [split, setSplit] = useState<{ ad: boolean; org: boolean }>(() => { try { return JSON.parse(localStorage.getItem("entry_split") || ""); } catch { return { ad: false, org: false }; } });
  const setSp = (x: { ad: boolean; org: boolean }) => { setSplit(x); try { localStorage.setItem("entry_split", JSON.stringify(x)); } catch { /* */ } };
  const [chosen, setMetrics] = useState<(keyof M)[]>(["views"]);
  const metrics = METRICS.map(([key]) => key).filter(key => chosen.includes(key));     // до 5 показателей рядом
  const [perDay, setPerDay] = useState(true);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [uploadError, setUploadError] = useState("");
  const [uploadRevision, setUploadRevision] = useState(0);
  const [replaceDay, setReplaceDay] = useState("");
  const [replaceOpen, setReplaceOpen] = useState(false);
  const replaceFile = useRef<HTMLInputElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const nms = nm.replace(/\s+/g, "");
  const q = new URLSearchParams({ mode, ...(staff ? { staff } : {}), ...(nms ? { nm_ids: nms } : {}), ...(mode === "reports" && pick.length ? { reports: pick.join(",") } : {}) });
  const context = JSON.stringify([shop, q.toString()]);
  const d = loaded?.key === context ? loaded.data : null;
  const request = useRef(0);
  const load = () => {
    const seq = ++request.current;
    return http.get<Data>(`/api/shops/${shop}/entry_points?${q}`).then(v => { if (seq === request.current) setLoaded({ key: context, data: v }); })
      .catch(e => { if (seq === request.current) setErr(e.message); });
  };
  useEffect(() => { setLoaded(null); setErr(""); load(); return () => { ++request.current; }; }, [shop, nms, staff, mode, pick.join(","), uploadRevision]);   // eslint-disable-line react-hooks/exhaustive-deps
  const setM = (m: Mode) => { setMode(m); try { localStorage.setItem("entry_mode", m); } catch { /* */ } };
  const upload = async (list: File[], day = "") => {
    if (!list.length || (day && !confirm(`Применить файл «${list[0].name}» за ${dd(day)}.${day.slice(0, 4)}? Он заменит все строки этого дня в выбранном магазине.`))) return;
    setUploadError(""); setErr(""); setMsg("");
    setBusy(true);
    for (const f of list) {
      try {
        const r = await fetch(`/api/shops/${shop}/entry_points?name=${encodeURIComponent(f.name)}${day ? `&expected_day=${day}` : ""}`, { method: "POST", body: f, credentials: "same-origin",
          headers: { "Content-Type": "application/octet-stream" } });
        const j = await r.json();
        if (!r.ok) throw new Error(j.detail || r.statusText);
        setMsg(`${j.replaced ? "Отчёт заменён" : "Отчёт загружен"} за ${dd(j.d_from)}${j.d_to === j.d_from ? "" : "–" + dd(j.d_to)} · строк: ${j.rows} · артикулов: ${j.articles}`);
      } catch (e) { setUploadError(previous => [previous, `${f.name}: ${(e as Error).message}`].filter(Boolean).join(" · ")); }
    }
    setBusy(false);
    setUploadRevision(x => x + 1);
  };
  const kindOf = (k: keyof M) => METRICS.find((m) => m[0] === k)?.[2] || "n";
  const titleOf = (k: keyof M) => k === "clicks" && split.ad ? "Переходы / клики рекламы" : METRICS.find((m) => m[0] === k)?.[1] || k;
  const toggle = (k: keyof M) => setMetrics((xs) => xs.includes(k) ? (xs.length > 1 ? xs.filter((x) => x !== k) : xs)
    : [...(xs.length >= 5 ? xs.slice(1) : xs), k]);
  const anyN = metrics.some((k) => kindOf(k) === "n");
  const val = (metric: keyof M, m: M | undefined, p: Per): number | null => {
    if (!m) return null;
    const v = m[metric] as number | null | undefined;
    if (v == null) return null;
    return kindOf(metric) === "n" && perDay ? v / days(p) : v;
  };
  const fmt = (metric: keyof M, v: number | null) => v == null ? "—" : kindOf(metric) === "p" ? (v * 100).toFixed(1).replace(".", ",") + " %"
    : perDay && v < 100 ? v.toFixed(1).replace(".", ",") : nf.format(v);
  const dyn = (metric: keyof M, a: number | null, b: number | null) => {           // a — новее, b — старше
    const kind = kindOf(metric);
    if (a == null || b == null) return null;
    if (kind === "p") return { t: `${a - b >= 0 ? "+" : "−"}${(Math.abs(a - b) * 100).toFixed(1).replace(".", ",")} п.п.`, good: a >= b };
    if (!b) return null;
    const ch = (a - b) / b;
    return { t: `${ch >= 0 ? "+" : "−"}${Math.abs(ch * 100).toFixed(0)} %`, good: ch >= 0 };
  };
  const per = d?.periods || [];
  const [showDashboard, setShowDashboard] = useState(false);
  const end = per.reduce((last, p) => p.d_to > last ? p.d_to : last, "");
  const dashQuery = new URLSearchParams({ ...(end ? { date_to: end } : {}), ...(staff ? {staff} : {}), ...(nms ? {nm_ids: nms} : {}) });
  const dashUrl = `/api/shops/${shop}/entry_points/dashboard_charts?${dashQuery}`;
  const actions = useEntryActions(shop, nms, per);
  const chart = useMemo(() => {
    if (!d || mode !== "days" || per.length < 2) return null;
    const k = metrics[0], asc = [...per].reverse();
    const top = d.points.slice(0, 8);
    return {
      tooltip: { trigger: "axis", valueFormatter: (v: number) => fmt(k, v) },
      legend: { type: "scroll", bottom: 0 },
      grid: { left: 50, right: 20, top: 30, bottom: 50 },
      title: { text: titleOf(k) + " по дням", left: 0, textStyle: { fontSize: 13 } },
      xAxis: { type: "category", data: asc.map((p) => dd(p.d_to)) },
      yAxis: { type: "value", axisLabel: { formatter: (v: number) => kindOf(k) === "p" ? (v * 100).toFixed(0) + "%" : nf.format(v) } },
      series: top.map((r) => ({ name: r.point, type: "line", smooth: true, symbolSize: 4,
        data: asc.map((p) => { const m = r.cells[p.id]; return m ? (m[k] as number | null) : null; }) })),
    };
  }, [d, mode, metrics.join(",")]);   // eslint-disable-line react-hooks/exhaustive-deps
  const cells = (row: Record<string, M>, bold: boolean) => per.map((p, i) => <Fragment key={p.id}>{metrics.map((k, mi) => {
    const a = val(k, row[String(p.id)], p), b = i + 1 < per.length ? val(k, row[String(per[i + 1].id)], per[i + 1]) : null;
    const partial = partialValue(row[String(p.id)], k), previousPartial = i + 1 < per.length && partialValue(row[String(per[i+1].id)], k);
    const x = partial || previousPartial ? null : dyn(k, a, b);
    const scale = kindOf(k) === "p" ? 100 : 1;
    const color = changeCell(partial ? null : a, previousPartial ? null : b, growth, decline, mi === 0 ? "entry-period-start" : "", gradient, scale);
    const display = fmt(k, a) + (partial && a != null ? "*" : "");
    return <Fragment key={k}><td {...color} title={partial && a != null ? PARTIAL_NOTE : color.title}>{bold ? <b>{display}</b> : display}</td>
      {i + 1 < per.length && !hideChg && <td className={x && !singleToZero(a, b, scale) ? (x.good ? "t-good" : "t-bad") : ""}>{x?.t || ""}</td>}</Fragment>;
  })}</Fragment>);
  return (
    <div className="entry">
      <div className="rnp-bar">
        {d?.can_edit && <>
          <input ref={file} type="file" accept=".xlsx,.zip" multiple hidden onChange={(e) => { upload(Array.from(e.target.files || [])); e.target.value = ""; }} />
          <button disabled={busy} onClick={() => file.current?.click()}>{busy ? "Загружаю…" : "⬆ Загрузить отчёт из ЛК WB"}</button>
          <button disabled={busy} aria-expanded={replaceOpen} onClick={() => setReplaceOpen(!replaceOpen)}>Заменить отчёт за день</button>
          {replaceOpen && <label>День отчёта <input type="date" value={replaceDay} onChange={e => setReplaceDay(e.target.value)} /></label>}
          {replaceOpen && <button disabled={busy || !replaceDay} onClick={() => replaceFile.current?.click()}>Выбрать исправленный файл</button>}
          <input ref={replaceFile} type="file" accept=".xlsx,.zip" hidden onChange={e => { upload(Array.from(e.target.files || []), replaceDay); e.target.value = ""; }} />
        </>}
        <span className="hint">Столбцы:</span>
        {([["days", "По дням (30)"], ["weeks", "Неделя к неделе"], ["reports", "Загруженные отчёты"]] as [Mode, string][]).map(([m, t]) =>
          <button key={m} className={mode === m ? "on" : ""} onClick={() => setM(m)}>{t}</button>)}
        <span className="hint">{nms || staff ? "Выбранные артикулы (вверху страницы)" : "Весь магазин — артикулы выбираются вверху страницы"}</span>
        <span className="hint">Показатели (до 5):</span>
        {METRICS.map(([k, t]) => <button key={k} className={metrics.includes(k) ? "on" : ""} onClick={() => toggle(k)}>{t}</button>)}
        <label className="chk"><input type="checkbox" checked={split.ad} onChange={(e) => setSp({ ...split, ad: e.target.checked })} /> из них рекламных</label>
        <label className="chk"><input type="checkbox" checked={split.org} onChange={(e) => setSp({ ...split, org: e.target.checked })} /> из них органики</label>
        {anyN && <label className="chk" title="Периоды разной длины (неделя, 2 недели) — сравнивать удобнее в среднем за день">
          <input type="checkbox" checked={perDay} onChange={(e) => setPerDay(e.target.checked)} /> в день</label>}
        {msg && <span className="ok">{msg}</span>}
      </div>
      {d && d.reports.length > 0 && <details className="acc-box"><summary>Управление загруженными отчётами ({d.reports.length})</summary>
        {mode === "reports" && <div className="hint">Отметьте отчёты, которые сравнить (до 30); без отметок — 8 последних.
          {pick.length > 0 && <button className="link" onClick={() => setPick([])}>сбросить выбор</button>}</div>}
        {d.reports.map((r) => <div key={r.id} className="acc-row"><span>
          {mode === "reports" && <input type="checkbox" checked={pick.includes(r.id)} onChange={(e) => setPick((xs) => e.target.checked ? [...xs, r.id].slice(-30) : xs.filter((x) => x !== r.id))} />}
          {dd(r.d_from)}–{dd(r.d_to)}</span>
          <span className="hint">{r.file_name} · {r.who || ""} · {new Date(r.uploaded_at).toLocaleString("ru-RU")}</span>
          {d.can_edit && <button className="link" onClick={() => { if (confirm(`Удалить отчёт за ${r.d_from}–${r.d_to}? Будет удалён только этот файл со строками за указанный период.`)) http.del(`/api/shops/${shop}/entry_points/${r.id}`).then(() => setUploadRevision(x => x + 1)).catch(e => setErr(e.message)); }}>Удалить отчёт</button>}
        </div>)}</details>}
      {uploadError && <div className="err" role="alert">{uploadError}</div>}
      {err && <div className="err">{err}</div>}
      <div className="hint">Отчёта нет в API WB. Скачайте в ЛК WB: «Аналитика» → «Портрет покупателя» → «Точки входа» → период → «Скачать», и загрузите сюда
        (xlsx или zip), либо поставьте плагин Chrome — он качает отчёт сам за каждый день. Каждый период — отдельный столбец, повтор того же периода заменяет прошлый. CTR и конверсии считаем из штук (в файле WB они округлены).</div>
      {d?.ad_note && (split.ad || split.org) && <details className="hint"><summary>* — неполные данные · CPC без показов · подробнее</summary>{d.ad_note}</details>}
      {d && !per.length && <div className="hint">{mode !== "reports" && d.reports.length ? "Дневных отчётов пока нет — их качает плагин Chrome (Аккаунт → «Плагин Chrome») или загрузите отчёт за один день." : "Пока ничего не загружено."}</div>}
      {mode === "weeks" && per.length > 0 && <div className="hint">Окна по 7 дней от последнего загруженного дня; «в день» — среднее по дням, за которые есть отчёт.</div>}
      {chart && <button className="btn" aria-expanded={showChart} onClick={() => { setShowChart(!showChart); try { localStorage.setItem("entry_chart", showChart ? "0" : "1"); } catch { /* no storage */ } }}>
        {showChart ? "Скрыть график" : "Показать график"}</button>}
      <div><button className="btn" aria-expanded={showDashboard} onClick={() => setShowDashboard(!showDashboard)}>
        {showDashboard ? "Скрыть графики дашбордов" : "Показать графики дашбордов"}</button></div>
      {showDashboard && d && <DashboardGraphs key={dashUrl} url={dashUrl} />}
      {actions.controls}
      {actions.dialog}
      {chart && showChart && <div className="acc-box"><ReactECharts opts={SVG_CHART} option={chart} style={{ height: 300 }} notMerge /></div>}
      {per.length > 0 && <div className="rnp-wrap">
        <table className={"rnp-t entry-t entry-detail-table" + (pinPoints ? " entry-pin" : "")}>
          <thead>{actions.enabled && <tr className="entry-actions-row"><th /><th className="entry-point-cell">Действия по артикулу</th>
            {per.map((p, i) => <th key={p.id} className="entry-period-start" colSpan={metrics.length * (i + 1 < per.length && !hideChg ? 2 : 1)}>
              {actions.cell(p.d_from,d?.points.some(point=>point.cells[p.id]) ? d.total?.[p.id]?.orders : null)}</th>)}</tr>}
            <tr><th rowSpan={2}>Раздел</th><th className="entry-point-cell" rowSpan={2}>Точка входа</th>
            {per.map((p, i) => <th key={p.id} colSpan={metrics.length * (i + 1 < per.length && !hideChg ? 2 : 1)} className="rnp-month entry-period-start">
              {dd(p.d_from)}–{dd(p.d_to)} <span className="hint">{days(p)} дн.</span></th>)}</tr>
            <tr>{per.map((p, i) => <Fragment key={p.id}>{metrics.map((k, mi) => <Fragment key={k}><th className={mi === 0 ? "entry-period-start" : ""}>{titleOf(k)}</th>
              {i + 1 < per.length && !hideChg && <th className="hint">изм.</th>}</Fragment>)}</Fragment>)}</tr></thead>
          <tbody>
            {d?.total && <tr className="rnp-first"><td /><td className="entry-point-cell"><b>Итого {nm ? "по артикулу" : "по магазину"}</b></td>
              {cells({ ...Object.fromEntries(per.filter((p) => d.total![p.id]).map((p) => [p.id, { ...d.total![p.id], share: 1 }])) }, true)}</tr>}
            {d?.ads && ([...(split.ad ? [
              ["total", "↳ из них реклама (вся)"],
              ["search", "↳ реклама в поиске"], ["search_cpm", "↳ CPM · поиск"], ["search_cpc", "↳ CPC · поиск"],
              ...(Object.values(d.ads).some(a => a.unknown_payment) ? [["search_unknown", "↳ Тип не определён · поиск"]] : []),
              ["rest", "↳ реклама вне поиска (оценка)"], ["rest_cpm", "↳ CPM · вне поиска"], ["rest_cpc", "↳ CPC · вне поиска"],
              ...(Object.values(d.ads).some(a => a.unknown_payment) ? [["rest_unknown", "↳ Тип не определён · вне поиска"]] : [])
            ] : []), ...(split.org ? [["organic", "↳ органика (расч.)"]] : [])] as [AdKey, string][]).map(([k, t]) =>
              <tr key={"ads" + k} className="hint" data-ad-row={k}><td /><td className="entry-point-cell" style={{paddingLeft: k.includes("_") ? 28 : 8}}>{t}</td>
                {cells(Object.fromEntries(per.map(p => [p.id, { ...d.ads![p.id]?.[k], share: null } as M])), false)}</tr>)}
            {(d?.points || []).map((r) => (
              <tr key={r.section + r.point}>
                <td className="hint">{r.section}</td><td className="entry-point-cell">{r.point}</td>
                {cells(r.cells, false)}
              </tr>))}
          </tbody>
        </table>
      </div>}

    </div>
  );
}
