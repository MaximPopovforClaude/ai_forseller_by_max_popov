import { useEffect, useMemo, useState } from "react";
import ReactECharts from "echarts-for-react";
import { ManagerPicker } from "./ManagerPicker";
import { http } from "./api";

const SVG_CHART = { renderer: "svg" as const };

type K = "buyouts" | "margin" | "ads" | "profit";
type OrderBreakdown = Record<"gross" | "expected" | "commission" | "cost" | "logistics" | "ads" | "other" | "tax" | "qty" | "showcase", number>;
type Profit = { order_breakdown?: OrderBreakdown; order_profit?: number | null; order_gap?: { known: number | null; total: number | null; reasons: string[] } };
type V = Record<K, number> & Profit & { orders: number | null; cost_sold?: number | null };
type Shop = { id: number; title: string; mp: string; workspace: string | null; series?: Record<string, V | (Profit & { orders_only: true })>; stale?: boolean; error?: string };
type Res = { days: string[]; today: string; shops: Shop[]; staff: { id: number; name: string; workspace: string }[] };

const KEYS: K[] = ["buyouts", "margin", "ads", "profit"];
// строки таблицы: суммы ₽ и доли (из сумм, не среднее процентов)
const ROWS: { key: string; title: string; pct?: boolean; f: (v: V) => number | null }[] = [
  { key: "orders", title: "Заказы, ₽", f: (v) => v.orders },
  { key: "buyouts", title: "Выкупы, ₽", f: (v) => v.buyouts },
  { key: "cost_sold", title: "Себестоимость проданного, ₽", f: (v) => v.cost_sold ?? null },
  { key: "margin", title: "Маржа, ₽", f: (v) => v.margin },
  { key: "margin_p", title: "Маржа, % от выкупов", pct: true, f: (v) => (v.buyouts ? v.margin / v.buyouts : 0) },
  { key: "ads", title: "Реклама, ₽", f: (v) => -v.ads },
  { key: "drr", title: "ДРР от заказов, %", pct: true, f: (v) => (v.orders == null ? null : v.orders ? -v.ads / v.orders : 0) },
  { key: "profit", title: "Прибыль, ₽", f: (v) => v.profit },
  { key: "order_profit", title: "Оперативная прибыль по заказам, ₽", f: (v) => v.order_profit ?? null },
  { key: "profit_p", title: "Прибыль, % от выкупов", pct: true, f: (v) => (v.buyouts ? v.profit / v.buyouts : 0) },
  { key: "return_on_cost", title: "Рентабельность, %", pct: true, f: (v) => v.cost_sold != null && v.cost_sold > 0 ? v.profit / v.cost_sold : null },
];
const LINES: { key: string; color: string }[] = [
  { key: "orders", color: "#7c3aed" }, { key: "buyouts", color: "#0891b2" }, { key: "margin", color: "#ea580c" },
  { key: "cost_sold", color: "#a16207" }, { key: "return_on_cost", color: "#0d9488" },
  { key: "profit", color: "#16a34a" }, { key: "order_profit", color: "#2563eb" }, { key: "ads", color: "#db2777" }, { key: "drr", color: "#94a3b8" },
];
const rub = (x: number) => Math.round(x).toLocaleString("ru-RU");
const pct = (x: number | null | undefined) => x == null ? "—" : (x * 100).toFixed(1).replace(".", ",") + " %";
type Sum = V & { knownOrderProfit: number; missingOrderProfit: number; partialOrderProfit: number; ordinaryDays: number };
const zero = (): Sum => ({ knownOrderProfit: 0, missingOrderProfit: 0, partialOrderProfit: 0, ordinaryDays: 0, orders: 0, buyouts: 0, margin: 0, ads: 0, profit: 0, order_profit: 0, cost_sold: 0 });
function add(target: Sum, value: NonNullable<Shop["series"]>[string] | undefined) {
  if (value?.order_profit == null) target.missingOrderProfit++;
  else {
    target.order_profit = (target.order_profit ?? 0) + value.order_profit;
    target.knownOrderProfit++;
    if (value.order_gap) target.partialOrderProfit++;
  }
  if (!value || "orders_only" in value) return;
  target.ordinaryDays++;
  for (const key of KEYS) target[key] += value[key];
  target.orders = target.orders != null && value.orders != null ? target.orders + value.orders : null;
  // An old/missing cost field must not produce a partial total or NaN.
  target.cost_sold = target.cost_sold != null && Number.isFinite(value.cost_sold)
    ? target.cost_sold + value.cost_sold! : null;
}
function readRow(row: typeof ROWS[number], values: Sum) {
  if (row.key === "order_profit") return values.knownOrderProfit ? values.order_profit ?? null : null;
  return values.ordinaryDays ? row.f(values) : null;
}
function show(row: typeof ROWS[number], values: Sum, rubles = false) {
  const value = readRow(row, values);
  const partial = row.key === "order_profit" && (values.missingOrderProfit + values.partialOrderProfit) > 0 ? "*" : "";
  return value == null ? "—" : row.pct ? pct(value) : rub(value) + (rubles ? " ₽" : "") + partial;
}
function gapLabel(v?: Profit) {
  const gap = v?.order_gap;
  const amount = v?.order_profit;
  const reason = gap?.reasons?.length ? "Не хватает данных — " + gap.reasons.join(", ") : "";
  const coverage = gap?.total != null ? `Учтено ${gap.known ?? 0} из ${gap.total} шт.` : "";
  return [amount == null ? "Нет расчёта" : gap ? "Частичная сумма" : "Полный расчёт", coverage, reason].filter(Boolean).join(" · ");
}
function WbBreakdown({ shop, title, days }: { shop: Shop; title: string; days: string[] }) {
  const values = days.map(day => shop.series?.[day]);
  const parts = values.flatMap(v => v?.order_breakdown && v.order_profit != null ? [v.order_breakdown] : []);
  if (!parts.length) return null;
  const total = (key: keyof OrderBreakdown) => parts.reduce((sum, item) => sum + item[key], 0);
  const gross = total("gross");
  const orders = values.flatMap(v => v && "orders" in v && v.orders != null ? [v.orders] : []);
  const profit = values.reduce((sum, v) => sum + (v?.order_profit ?? 0), 0);
  const partial = parts.length < days.length || values.some(v => v?.order_gap);
  return <tr>
    <td>{title}</td><td>{parts.length} из {days.length}</td><td>{rub(total("qty"))}</td>
    <td>{rub(gross)}</td><td>{orders.length === days.length ? rub(orders.reduce((a,b) => a+b, 0) - gross) : "—"}</td>
    <td>{pct(gross ? total("expected") / gross : null)}</td><td>{rub(total("expected"))}</td>
    <td>{rub(total("commission"))}</td><td>{rub(total("logistics"))}</td><td>{rub(-total("cost"))}</td>
    <td>{rub(total("ads"))}</td><td>{rub(total("other"))}</td><td>{rub(total("tax"))}</td>
    <td><b>{rub(profit)}{partial && "*"}</b></td><td>{rub(total("showcase"))}</td>
  </tr>;
}

const shortDate = (d: string) => d.slice(8) + "." + d.slice(5, 7);
const OFF = "total_off";

/** 📊 Сумма магазинов: ключевые показатели по дням за месяц, сложенные по выбранным магазинам (по умолчанию — все доступные). */
export function Total({ dark, presentation, onPresentationChange, shopIds }: {
  dark: boolean; presentation: boolean; onPresentationChange: (value: boolean) => void; shopIds: number[];
}) {
  const [r, setR] = useState<Res | null>(null);
  const [err, setErr] = useState("");
  const [off, setOff] = useState<number[]>(() => { try { return JSON.parse(localStorage.getItem(OFF) || "[]"); } catch { return []; } });
  const [staff, setStaff] = useState<string>("");            // менеджер: только его артикулы во всех его магазинах
  const [staffList, setStaffList] = useState<Res["staff"]>([]);
  useEffect(() => {
    let alive = true;
    setR(null); setErr("");
    http.get<Res>(`/api/total${staff ? `?staff=${staff}` : ""}`).then((x) => {
      if (!alive) return;
      setR(x); if (!staff) setStaffList(x.staff);
    }).catch((e) => { if (alive) setErr(e.message); });
    return () => { alive = false; };
  }, [staff]);
  const save = (n: number[]) => { setOff(n); try { localStorage.setItem(OFF, JSON.stringify(n)); } catch { /* нет хранилища */ } };
  const on = useMemo(() => (r?.shops || []).filter((s) => s.series && !off.includes(s.id)), [r, off]);
  const sum = useMemo(() => {
    const by: Record<string, Sum> = {};
    const all = zero();
    for (const d of r?.days || []) by[d] = zero();
    for (const s of on) for (const d of Object.keys(by)) {
      const v = s.series![d];
      add(by[d], v); add(all, v);
    }
    return { by, all };
  }, [r, on]);
  // All authorized shop IDs, rather than filtered row positions: numbers stay
  // stable when changing managers or toggling stores. No names in DOM titles.
  const numbered = [...new Set([...shopIds, ...(r?.shops || []).map(s => s.id)])].sort((a, b) => a - b);
  const name = (s: Shop) => presentation ? String(numbered.indexOf(s.id) + 1) : s.title;
  const error = (s: Shop) => s.error ? (presentation ? "Данные магазина пока недоступны" : s.error) : "";
  const toolbar = <div className="total-presentation-bar"><b>Сумма магазинов</b>
    <button className={presentation ? "on" : ""} aria-pressed={presentation} onClick={() => onPresentationChange(!presentation)}>
      {presentation ? "Обычная версия" : "Версия для демонстрации"}</button>
    {presentation && <span className="hint">Названия скрыты. Финансовые показатели настоящие.</span>}
  </div>;
  if (err) return <div className="total">{toolbar}<div className="err">{presentation ? "Не удалось загрузить показатели. Попробуйте открыть раздел позже." : err}</div></div>;
  if (!r) return <div className="total">{toolbar}<div className="hint">Складываю магазины…</div></div>;
  const days = r.days;
  const desc = [...days].reverse();
  const hasOz = on.some((s) => s.mp === "ozon");
  const wss = [...new Set(r.shops.map((s) => s.workspace || ""))];
  const txt = dark ? "#e6e8ee" : "#1d2330";
  const fullDays = days.filter(d => !sum.by[d].missingOrderProfit && !sum.by[d].partialOrderProfit).length;
  const partialDays = days.filter(d => sum.by[d].knownOrderProfit > 0).length - fullDays;
  const opt = {
    tooltip: { trigger: "axis" },
    legend: { type: "scroll", textStyle: { color: txt }, selected: { "Реклама, ₽": false, "ДРР от заказов, %": false, "Себестоимость проданного, ₽": false, "Рентабельность, %": false } },
    grid: { left: 70, right: 50, top: 40, bottom: 30 },
    xAxis: { type: "category", data: days.map((d) => `${d.slice(8)}.${d.slice(5, 7)}`), axisLabel: { color: txt } },
    yAxis: [{ type: "value", axisLabel: { color: txt, formatter: (x: number) => (Math.abs(x) >= 1e6 ? `${x / 1e6} млн` : Math.abs(x) >= 1e3 ? `${x / 1e3} тыс` : x) } },
      { type: "value", axisLabel: { color: txt, formatter: (x: number) => `${Math.round(x * 100)} %` }, splitLine: { show: false } }],
    series: LINES.map((l) => {
      const row = ROWS.find((x) => x.key === l.key)!;
      return { name: row.title, type: "line", smooth: true, yAxisIndex: row.pct ? 1 : 0, itemStyle: { color: l.color },
        ...(row.key === "order_profit" ? { z: 5, symbol: "diamond", symbolSize: 7, showAllSymbol: true, connectNulls: false } : {}),
        tooltip: { valueFormatter: (x: number | null, i: number) => row.key === "order_profit" && sum.by[days[i]]
          ? show(row, sum.by[days[i]], true) : x == null ? "—" : (row.pct ? pct(x) : rub(x) + " ₽") },
        data: days.map((d) => readRow(row, sum.by[d])) };
    }),
  };
  return (
    <div className="total">
      {toolbar}
      <div className="acc-box">
        <div className="board-bar"><b>Магазины</b>
          <button className="link" onClick={() => save([])}>все</button>
          <button className="link" onClick={() => save(r.shops.map((s) => s.id))}>ни одного</button>
          <span className="hint">Выбор запоминается. Заказы WB — сумма из воронки продаж до СПП.</span>
          {staffList.length > 0 && <ManagerPicker value={staff} onChange={setStaff}
            items={staffList.map((s, i) => ({ id: s.id, name: presentation ? `Менеджер ${i + 1}` : `${s.name}${new Set(staffList.map(x => x.workspace)).size > 1 ? ` · ${s.workspace}` : ""}` }))} />}</div>
        {wss.map((w) => (
          <div key={w} className="total-shops">
            {!presentation && wss.length > 1 && <span className="total-ws">{w || "—"}</span>}
            {r.shops.filter((s) => (s.workspace || "") === w).map((s) => (
              <label key={s.id} className={"total-shop" + (s.error ? " dis" : "")} title={error(s)}>
                <input type="checkbox" disabled={!!s.error} checked={!s.error && !off.includes(s.id)}
                  onChange={(e) => save(e.target.checked ? off.filter((x) => x !== s.id) : [...off, s.id])} />
                {name(s)} <span className="total-mp">{s.mp === "ozon" ? "Ozon" : s.mp === "ym" ? "Маркет" : "WB"}</span>{s.error && <i> — {error(s)}</i>}
              </label>))}
          </div>))}
      </div>
      {!on.length ? <div className="hint">Выберите хотя бы один магазин.</div> : <>
        <div className="total-kpi">
          {ROWS.filter((x) => !x.key.endsWith("_p")).map((x) => (
            <div key={x.key} className="total-tile"><div className="t">{x.title.replace(", ₽", "").replace(", %", "")} за 30 дней</div>
              <div className="v">{show(x, sum.all, true)}</div>
              {x.key === "order_profit" && <div className="s">Полных дней {fullDays} из {days.length}{partialDays > 0 && ` · частичных ${partialDays}`}</div>}
              {(x.key === "margin" || x.key === "profit") && <div className="s">{pct(ROWS.find((y) => y.key === x.key + "_p")!.f(sum.all))} от выкупов</div>}
            </div>))}
        </div>
        <details className="acc-box total-coverage">
          <summary>Оперативная прибыль по заказам · расчёт по магазинам и дням</summary>
          <p className="hint">* Учтена часть заказов или магазинов. Прочерк означает, что расчёта нет. Нажмите на ячейку со звёздочкой или прочерком, чтобы увидеть причину.</p>
          {on.some(s => days.some(d => s.series?.[d]?.order_breakdown)) && <>
            <h4>Как рассчитана прибыль по заказам WB за 30 дней, ₽</h4>
            <p className="hint">Обычная прибыль относится к дате выкупа. В оценке берём дату заказа, ожидаемый выкуп и комиссию по оферте.
              Заказы без необходимых данных исключены. Их сумма до СПП показана отдельно, если известны все дни.</p>
            <div className="board-wrap"><table className="board-t total-t">
              <thead><tr>{["Магазин", "Дней с расчётом", "Учтено, шт.", "В расчёте", "Вне расчёта", "Выкуп, %", "Ожидаемые выкупы",
                "Комиссия", "Логистика", "Себестоимость", "Реклама УПД", "Хранение и приёмка", "Налоги", "Прибыль", "СПП с витрины, шт."].map(t => <th key={t}>{t}</th>)}</tr></thead>
              <tbody>{on.map(s => <WbBreakdown key={s.id} shop={s} days={days} title={name(s)} />)}</tbody>
            </table></div>
          </>}
          {on.some(s => s.mp === "ozon" && days.some(d => s.series?.[d]?.order_gap && s.series?.[d]?.order_profit != null)) &&
            <p className="hint">В частичной оценке Ozon весь расход на рекламу за день учтён один раз.</p>}
          <div className="board-wrap"><table className="board-t total-t">
            <thead><tr><th>Магазин</th><th>Полных дней</th>{desc.map(d => <th key={d}>{shortDate(d)}</th>)}</tr></thead>
            <tbody>{on.map(s => <tr key={s.id}><td>{name(s)} <span className="total-mp">{s.mp === "ozon" ? "Ozon" : s.mp === "ym" ? "Маркет" : "WB"}</span></td>
              <td>{days.filter(d => s.series?.[d]?.order_profit != null && !s.series[d].order_gap).length} из {days.length}</td>
              {desc.map(d => {
                const v = s.series?.[d];
                const money = v?.order_profit == null ? "—" : rub(v.order_profit) + (v.order_gap ? "*" : "");
                return <td key={d} title={gapLabel(v)}>{v?.order_profit == null || v.order_gap
                  ? <details><summary>{money}</summary><div>{gapLabel(v)}</div></details> : money}</td>;
              })}</tr>)}</tbody>
          </table></div>
        </details>
        <div className="acc-box"><ReactECharts opts={SVG_CHART} option={opt} style={{ height: 340 }} notMerge /></div>
        <div className="hint">WB — как во вкладке «4#ДашбордПоДням» (выкупы, маржа и прибыль — по дню выкупа), Ozon — как в «3#Дашборд» (выкупы и
          оперативная прибыль — по начислениям Ozon). Сегодня — неполный день{hasOz ? "; для Ozon сегодня включена только оценка прибыли по заказам" : ""}.
          {on.some((s) => s.stale) && " Часть магазинов — по расчёту на утро, свежий считается фоном."}</div>
        <div className="hint">Оперативная прибыль по заказам учитывает ожидаемый выкуп и налог. Звёздочкой отмечен частичный расчёт по доступным заказам выбранных магазинов. Прочерк — нет расчёта. Себестоимость проданного — из того же дашборда, что и прибыль; в Ozon за вычетом возвратов.
          Рентабельность = прибыль / себестоимость проданного × 100 %. Итог считается из общих сумм выбранных магазинов.
          При неизвестной себестоимости или значении ≤ 0 рентабельность не рассчитывается.</div>
        <div className="board-wrap"><table className="board-t total-t">
          <thead><tr><th>Показатель</th><th>Итого</th>{desc.map((d) => <th key={d}>{d === r.today ? "сегодня" : `${d.slice(8)}.${d.slice(5, 7)}`}</th>)}</tr></thead>
          <tbody>{ROWS.map((x) => (
            <tr key={x.key} className={x.pct ? "pct" : ""}><td>{x.title}</td>
              <td><b>{show(x, sum.all)}</b></td>
              {desc.map((d) => { const v = x.f(sum.by[d]); return <td key={d} className={v != null && v < 0 ? "neg" : ""}>{show(x, sum.by[d])}</td>; })}
            </tr>))}</tbody>
        </table></div>
        <div className="board-wrap"><table className="board-t total-t">
          <thead><tr><th>Магазин за 30 дней</th>{ROWS.map((x) => <th key={x.key}>{x.title}</th>)}</tr></thead>
          <tbody>{on.map((s) => {
            const t = zero();
            for (const d of days) add(t, s.series![d]);
            return <tr key={s.id}><td>{name(s)} <span className="total-mp">{s.mp === "ozon" ? "Ozon" : s.mp === "ym" ? "Маркет" : "WB"}</span></td>
              {ROWS.map((x) => { const v = x.f(t); return <td key={x.key} className={v != null && v < 0 ? "neg" : ""}>{show(x, t)}</td>; })}</tr>;
          })}</tbody>
        </table></div>
      </>}
    </div>
  );
}
