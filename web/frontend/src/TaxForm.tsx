import { useEffect, useState } from "react";
import { api, type TabData, type PnlSelection, type TaxScenario } from "./api";

type Mode = NonNullable<TaxScenario["vat_mode"]>;
const percent = (n: unknown) => String(Number((Number(n ?? 0) * 100).toFixed(10)));
const number = (s: string) => /^\d+(?:[.,]\d+)?$/.test(s.trim()) ? Number(s.replace(",", ".")) : NaN;
const canDeduct = (v: string) => [10, 20, 22].includes(number(v));
const supportsMode = (regime: string) => ["УСН доход", "УСН доходы-расходы", "ОСНО", "ОСНО ИП (НДФЛ)"].includes(regime);

function draft(t?: Record<string, unknown>) {
  const regime = String(t?.regime ?? "");
  const vat = percent(t?.vat_rate);
  const oldOsno = regime.startsWith("ОСНО") && !t?.vat_mode;
  const mode: Mode = t?.vat_mode === "purchase" || t?.vat_mode === "both" ? t.vat_mode :
    oldOsno && canDeduct(vat) && (t?.cost_vat || t?.vat_deduct_wb) ? "both" : "sale";
  return { regime, rate: t ? percent(t.rate) : "", vat, mode, cost: !!t?.cost_vat,
    wb: percent(t?.vat_deduct_wb), supplier: t?.purchase_vat_rate ? percent(t.purchase_vat_rate) : oldOsno && t?.cost_vat ? vat : "",
    invoice: false, gross: "", input: "" };
}
type Draft = ReturnType<typeof draft>;

function readTax(d: Draft, wb: boolean, comparing: boolean): TaxScenario | string {
  const explicit = wb && supportsMode(d.regime);
  const deduct = explicit ? d.mode !== "sale" && canDeduct(d.vat) : !comparing || !d.regime.includes("УСН");
  const t: TaxScenario = {regime:d.regime, rate: comparing && d.regime === "ОСНО ИП (НДФЛ)" ? 0 : number(d.rate)/100,
    vat_rate:number(d.vat)/100, vat_deduct_wb:deduct ? number(d.wb)/100 : 0, cost_vat:(explicit || deduct) && d.cost};
  if (!t.regime || !(t.rate <= .5 && t.vat_rate <= .3 && t.vat_deduct_wb <= .3))
    return "Выберите СНО и введите ставки. Налог от 0 до 50%, НДС и вычет WB от 0 до 30%.";
  if (explicit) {
    t.vat_mode = deduct ? d.mode : "sale";
    if (deduct && d.cost) {
      const amount = number(d.input), gross = number(d.gross);
      const rate = d.invoice ? amount / (gross - amount) : number(d.supplier) / 100;
      if (!(rate > 0 && rate <= .3)) return "Проверьте НДС поставщика по документам. Ставка должна быть больше 0 и не выше 30%.";
      t.purchase_vat_rate = rate;
    }
    if (t.vat_mode === "purchase" && !t.cost_vat && !t.vat_deduct_wb)
      return "Укажите входной НДС по закупке или услугам WB.";
  }
  return t;
}

function VatFields({d, update, wb, comparing}: {
  d: Draft; update: (v: Partial<Draft>) => void; wb: boolean; comparing: boolean;
}) {
  const explicit = wb && supportsMode(d.regime);
  const eligible = canDeduct(d.vat);
  const deduct = eligible && d.mode !== "sale";
  const controls = explicit || !comparing || (!!d.regime && !d.regime.includes("УСН"));
  const special = [5,7].includes(number(d.vat));
  return <>
    <label>НДС, % <input inputMode="decimal" value={d.vat} onChange={e => {
      const vat = e.target.value;
      update({vat, ...([5, 7, 0].includes(number(vat)) ? {mode:"sale"} : {})});
    }} /></label>
    {explicit && <label>Учёт НДС <select value={eligible ? d.mode : "sale"} onChange={e => {
      const mode = e.target.value as Mode;
      update({mode, cost: mode !== "sale"});
    }}>
      <option value="sale">Только при продаже</option>
      <option value="purchase" disabled={!eligible}>Только при закупке</option>
      <option value="both" disabled={!eligible}>При закупке и продаже</option>
    </select></label>}
    {controls && <>
      <label>Вычет WB, % <input disabled={explicit && !deduct} inputMode="decimal" value={explicit && !deduct ? "0" : d.wb}
        onChange={e => update({wb:e.target.value})} /></label>
      <label><input type="checkbox" checked={d.cost} onChange={e => update({cost:e.target.checked,
        ...(explicit && e.target.checked && eligible && d.mode === "sale" ? {mode:"both"} : {})})}/> Закупка с НДС</label>
    </>}
    {explicit && deduct && d.cost && <>
      <label>НДС поставщика <select value={d.invoice ? "amount" : "rate"} onChange={e => update({invoice:e.target.value === "amount"})}>
        <option value="rate">По ставке</option><option value="amount">По суммам из документа</option>
      </select></label>
      {d.invoice ? <>
        <label>Закупка с НДС, ₽ <input inputMode="decimal" value={d.gross} onChange={e => update({gross:e.target.value})} /></label>
        <label>В том числе НДС, ₽ <input inputMode="decimal" value={d.input} onChange={e => update({input:e.target.value})} /></label>
      </> : <label>НДС закупки, % <input inputMode="decimal" placeholder="Из УПД" value={d.supplier}
        onChange={e => update({supplier:e.target.value})} /></label>}
    </>}
    {explicit && <span className="hint tax-help">
      {!eligible ? (special ? "При ставке 5% или 7% входной НДС остаётся в стоимости. Вычет по товарам и услугам WB недоступен."
        : "Для вычета укажите общую ставку НДС 22% или 10% (для прежних периодов также 20%).")
        : !deduct ? "Начисляем НДС с продаж. Для вычета выберите «При закупке и продаже»."
        : <>{d.mode === "purchase" && "В этом сценарии НДС с продаж не начисляется. "}
          Указывайте только подтверждённый НДС. {d.cost && "Доля НДС применяется к себестоимости проданных товаров за вычетом возвратов по всему магазину. "}
          Если по услугам WB вычета нет, укажите 0%.</>}
    </span>}
  </>;
}

export function TaxForm({ shop, data, onSaved }: { shop: number; data: TabData; onSaved: () => void }) {
  const [d, set] = useState(() => draft(data.current));
  const [from, setFrom] = useState(() => new Date().toLocaleDateString("sv-SE", {timeZone:"Europe/Moscow"}).slice(0, 8) + "01");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const wb = data.shop?.marketplace === "wb";
  useEffect(() => { set(draft(data.current)); }, [data]);
  const update = (v: Partial<Draft>) => { set({...d,...v}); setMsg(""); };
  const submit = async () => {
    const tax = readTax(d, wb, false);
    if (typeof tax === "string") return setMsg(tax);
    if (!from) return setMsg("Укажите дату начала действия.");
    setBusy(true);
    try {
      await api.setTax(shop, {...tax, valid_from:from});
      setMsg("Сохранено. Отчёты пересчитываются.");
      onSaved();
    } catch (e) { setMsg("Ошибка сохранения. " + (e as Error).message); }
    finally { setBusy(false); }
  };
  return <div className="chart tax-form">
    <b>Система налогообложения</b>
    <label>Режим <select value={d.regime} onChange={e => update({regime:e.target.value})}>
      {(data.regimes || []).map(r => <option key={r}>{r}</option>)}</select></label>
    <label>Налоговая ставка, % <input inputMode="decimal" value={d.rate} onChange={e => update({rate:e.target.value})} /></label>
    <VatFields d={d} wb={wb} update={update} comparing={false} />
    <label>Действует с <input type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
    <button disabled={busy} onClick={submit}>Сохранить</button>
    {msg && <span role="status">{msg}</span>}
    <span className="hint">История настроек ниже. Новые параметры применяются с выбранной даты.</span>
  </div>;
}

export function TaxComparison({ value, regimes, onApply }: {
  value: PnlSelection; regimes?: string[]; onApply: (v: PnlSelection) => void;
}) {
  const [d, set] = useState(() => draft(value.scenario));
  const [error, setError] = useState("");
  const [dirty, setDirty] = useState(false);
  const update = (v: Partial<Draft>) => { set({...d,...v}); setDirty(true); setError(""); };
  const submit = () => {
    const scenario = readTax(d, true, true);
    if (typeof scenario === "string") return setError(scenario);
    setError(""); setDirty(false);
    onApply({months:value.months, scenario});
  };
  return <div className="chart tax-form compare-tax">
    <label>Последние месяцы <select value={value.months} onChange={e => onApply({...value, months:Number(e.target.value)})}>
      {Array.from({length:12}, (_, i) => <option key={i} value={i+1}>{i+1}</option>)}
    </select></label>
    <label>Альтернативная СНО <select aria-label="СНО для сравнения" value={d.regime}
      onChange={e => update({...draft(),regime:e.target.value})}>
      <option value="">Выбрать</option>
      {(regimes ?? (d.regime ? [d.regime] : [])).map(r => <option key={r}>{r}</option>)}
    </select></label>
    {d.regime === "ОСНО ИП (НДФЛ)" ? <span>НДФЛ по шкале с начала года</span> : <label>Ставка, %
      <input inputMode="decimal" value={d.rate} onChange={e => update({rate:e.target.value})} /></label>}
    <VatFields d={d} update={update} wb comparing />
    <button className="primary" disabled={!d.regime || !regimes} onClick={submit}>Сравнить</button>
    {value.scenario && <button onClick={() => { onApply({months:value.months}); setDirty(false); setError(""); }}>Только текущая СНО</button>}
    {error ? <span role="alert">{error}</span> : dirty && <span className="hint">Нажмите «Сравнить», чтобы обновить таблицу и выгрузку.</span>}
  </div>;
}
