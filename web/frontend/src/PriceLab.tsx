import { useEffect, useMemo, useRef, useState } from "react";
import { http } from "./api";

type Row = {
  nm_id: number; vendor_code: string | null; title: string | null; subject: string | null; photo: string | null;
  online: number | null; calc_price: number | null; new_base: number | null; base_price: number | null; discount: number;
  cost: number | null; logistics: number | null; commission: number; other: number; cost_total: number | null;
  margin_online: number | null; margin_online_pct: number | null; margin_calc: number | null; margin_calc_pct: number | null;
  stock: number | null; draft: number | null; draft_by: string | null; draft_at: string | null;
  club_price?: number | null; spp_matches?: boolean;
  show_price?: number | null; show_spp?: number | null; show_at?: string | null;
};
type Submission = { quote_id: number; status: string };
type Preview = { nonce: string; quote: number; nm: number; base: number; new_base: number; discount: number;
  seller: number; new_seller: number; ack: boolean; type_price: boolean; high: number };
type Lab = { pending?: Record<number, Submission>; write_reason?: string | null; other_pct: number; rows: Row[]; can_edit: boolean; mp?: string };

const nf = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const nf2 = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const m = (v: number | null) => (v == null ? "" : nf.format(v));
const p = (v: number | null) => (v == null ? "" : nf2.format(v * 100) + " %");

/** Формулы листа ОнлайнЦена: N = с/с + с/с×прочие; маржа = цена − N − логистика − цена×комиссия; новая цена до скидки = E/(100−скидка)×100. */
function calc(r: Row, other: number, price: number | null) {
  const N = r.cost == null ? null : r.cost + r.cost * other;
  const K = r.logistics ?? 0;
  const mr = (x: number | null) => (x == null || N == null ? null : x - N - K - x * r.commission);
  const E = price ?? r.online;
  const R = mr(E);
  const P = mr(r.online);
  return { N, P, O: P != null && r.online ? P / r.online : null, E, R, Q: R != null && E ? R / E : null,
    F: E != null && r.discount < 100 ? E / (100 - r.discount) * 100 : null };
}

const money = (v: number | null) => v == null ? "—" : nf2.format(v) + " ₽";
const statusText: Record<string, string> = { dispatching: "Отправляется", sent: "WB принял заявку",
  uncertain: "Приём заявки пока не подтверждён", applied: "WB применил цену", rejected: "Заявка отклонена" };

function PriceAction({ shop, row, price, pending, disabled, update, reload }: { shop: number; row: Row; price: number | null;
  pending?: Submission; disabled?: string | null; update: (value: Submission) => void; reload: () => void }) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [ack, setAck] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const root = `/api/shops/${shop}/repricer`;
  async function run(action: () => Promise<void>) {
    setBusy(true); setError("");
    try { await action(); } catch (e) { setError(e instanceof Error ? e.message : "Ошибка запроса"); }
    finally { setBusy(false); }
  }
  const active = pending && !["applied", "rejected"].includes(pending.status);
  const verify = async () => {
    const p = await http.post<Preview>(`${root}/manual/${row.nm_id}/preview`, { price, base: row.base_price, discount: row.discount });
    setPreview(p); setTyped(""); setAck(false);
  };
  const submit = async () => {
    if (!preview) return;
    const p = preview;
    setPreview(null);
    try {
      const result = await http.post<{status: string}>(root + "/submit", { quote: p.quote, nonce: p.nonce, nm: p.nm,
        base: p.base, new_base: p.new_base, discount: p.discount, confirmed: true, ack, typed_price: typed ? typed.replace(",", ".") : null });
      update({quote_id: p.quote, status: result.status});
    } catch (e) {
      reload();
      throw e;
    }
  };
  return <div className="lab-action">
    {pending && <span role="status">{statusText[pending.status] || "Статус уточняется"}</span>}
    {active ? <button disabled={busy} onClick={() => run(async () => {
      const result = await http.post<{status: string}>(`${root}/quotes/${pending.quote_id}/check`, {});
      update({...pending, status: result.status});
    })}>Проверить в WB</button> : preview ? <>
      <strong>Артикул {row.nm_id} · {row.vendor_code}</strong>
      <span>Цена со скидкой продавца {money(preview.seller)} → {money(preview.new_seller)}</span>
      <span>Базовая цена {money(preview.new_base)}, скидка {preview.discount}%</span>
      <small>Пороги проверены по цене после скидки продавца, до СПП и WB Клуба.</small>
      {preview.ack && <label><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)} />
        Подтверждаю снижение от {money(preview.high)} за сутки</label>}
      {preview.type_price && <label>Введите итоговую цену {money(preview.new_seller)}
        <input aria-label="Подтверждение итоговой цены" value={typed} onChange={e => setTyped(e.target.value)} /></label>}
      <button disabled={busy} onClick={() => setPreview(null)}>Отмена</button>
      <button disabled={busy || (preview.ack && !ack) || (preview.type_price && Number(typed.replace(",", ".")) !== preview.new_seller)}
        onClick={() => run(submit)}>Подтвердить и отправить в WB</button>
    </> : <button disabled={busy || !!disabled || price == null || price === row.online || row.base_price == null || row.discount >= 100}
      title={disabled || "Проверить введённую цену перед отправкой"} onClick={() => run(verify)}>Изменить цену</button>}
    {busy && <small role="status">Ждём ответ WB…</small>}
    {error && <small className="err" role="alert">{error}</small>}
  </div>;
}

export function PriceLab({ shop, selected = "", allowSend = false, wb = false }: {
  shop: number; selected?: string; allowSend?: boolean; wb?: boolean
}) {
  const [lab, setLab] = useState<Lab | null>(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");
  const [onlyDraft, setOnlyDraft] = useState(false);
  const [typed, setTyped] = useState<Record<number, string>>({});
  const [other, setOther] = useState<string>("");
  const send = wb && allowSend;
  const saves = useRef(new Map<number, Promise<void>>());
  const load = () => http.get<Lab>(`/api/shops/${shop}/manager/prices${send ? "/manual" : ""}`).then((x) => { setLab(x); setOther(nf2.format(x.other_pct * 100)); setErr(""); })
    .catch((e) => setErr(e.message));
  useEffect(() => { setLab(null); setTyped({}); load(); }, [shop]);
  const otherV = Number(other.replace(",", ".")) / 100;
  const rows = useMemo(() => {
    const ql = q.trim().toLowerCase();
    const scope = selected ? new Set(selected.split(",").map(Number)) : null;
    return (lab?.rows || []).filter((r) => (!scope || scope.has(r.nm_id)) && (!ql || `${r.vendor_code} ${r.nm_id} ${r.title} ${r.subject}`.toLowerCase().includes(ql))
      && (!onlyDraft || r.draft != null || typed[r.nm_id]));
  }, [lab, selected, q, onlyDraft, typed]);
  if (!lab && err) return <div className="err">{err}</div>;
  if (!lab) return <div className="hint">Загрузка…</div>;
  const oz = lab.mp === "ozon";
  const priceOf = (r: Row) => {
    const t = typed[r.nm_id];
    if (t !== undefined) { const v = Number(t.replace(",", ".").replace(/\s/g, "")); return /^\d+(?:[.,]\d{1,2})?$/.test(t.trim()) && v >= 1 && v <= 10_000_000 ? v : null; }
    return r.draft;
  };
  const save = (r: Row) => {
    const t = typed[r.nm_id];
    if (t === undefined) return;
    const v = priceOf(r);
    if (t.trim() && v == null) { setErr("Введите цену от 1 до 10 000 000 ₽ с точностью до копейки."); return; }
    setErr("");
    const previous = saves.current.get(r.nm_id) ?? Promise.resolve();
    const write = previous.then(() => http.put(`/api/shops/${shop}/manager/prices/${r.nm_id}`, { price: v })).then(() => {
      setLab((l) => l && { ...l, rows: l.rows.map((x) => (x.nm_id === r.nm_id ? { ...x, draft: v } : x)) });
      setTyped((s) => { if (s[r.nm_id] !== t) return s; const n = { ...s }; delete n[r.nm_id]; return n; });
    }).catch((e) => setErr("Не сохранилось: " + e.message));
    saves.current.set(r.nm_id, write);
    void write.finally(() => { if (saves.current.get(r.nm_id) === write) saves.current.delete(r.nm_id); });
  };
  const saveOther = () => {
    if (!Number.isFinite(otherV) || otherV < 0 || otherV > 0.5) { setErr("Прочие расходы — от 0 до 50 %"); return; }
    http.put(`/api/shops/${shop}/manager/other_pct`, { value: otherV }).then(load).catch((e) => setErr(e.message));
  };
  const drafts = rows.filter((r) => r.draft != null).length;
  const oth = Number.isFinite(otherV) ? otherV : lab.other_pct;
  const downloadFiltered = async () => {
    const result = await fetch(`/api/shops/${shop}/manager/prices.csv`, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(rows.filter(r => r.draft != null).map(r => r.nm_id))});
    if (!result.ok) throw Error("Не удалось скачать цены выбранных товаров.");
    const url = URL.createObjectURL(await result.blob());
    const a = document.createElement("a"); a.href = url; a.download = `new_prices_${shop}.csv`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <div className="board">
      {err && <div role="alert" className="err">{err}</div>}
      <div className="board-bar">
        <input className="q" placeholder="Поиск: артикул, название, предмет" value={q} onChange={(e) => setQ(e.target.value)} />
        <label title="Доля от себестоимости (как ячейка M1 листа): С/ст общая = с/с + с/с × прочие">Прочие расходы
          <input className="w60" value={other} disabled={!lab.can_edit} onChange={(e) => setOther(e.target.value)} onBlur={saveOther}
            onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} /> %</label>
        <label><input type="checkbox" checked={onlyDraft} onChange={(e) => setOnlyDraft(e.target.checked)} /> только с новой ценой ({drafts})</label>
        {drafts > 0 && allowSend && (selected || q.trim()) ? <button onClick={() => downloadFiltered().catch(e => setErr(e.message))}>⬇ Новые цены (CSV для ЛК {oz ? "Ozon" : "WB"})</button> : drafts > 0 && <a className="btn" href={`/api/shops/${shop}/manager/prices.csv`}>⬇ Новые цены (CSV для ЛК {oz ? "Ozon" : "WB"})</a>}
        <span className="hint">Ввод цены сохраняет черновик и пересчитывает маржу.{send && lab.can_edit && " Для отправки в WB подтвердите цену в строке товара."}</span>
      </div>
      {send && lab.write_reason && <p className="hint">Отправка цен недоступна. {lab.write_reason}</p>}
      <div className="board-wrap">
        <table className="board-t lab">
          <thead><tr>
            <th className="sx c0"></th><th className="sx c1">Артикул</th><th>{oz ? "Ост. FBO" : "Ост. WB"}</th>
            <th title="Текущая базовая цена (до скидки)">Цена до скидки</th><th>Скидка %</th>
            <th title={oz ? "Цена продавца со скидкой сейчас (API цен Ozon)" : "Цена со скидкой продавца сейчас (API цен WB)"}>Онлайн цена</th>
            {!oz && <><th title="Цена, которую видит покупатель на витрине WB (Москва, без личных скидок и кошелька). Проверяем раз в 30 минут с сервера в РФ">Цена на витрине</th>
              <th title="СПП = 1 − цена на витрине / онлайн цена">СПП %</th></>}
            <th className="hl" title="Цена со скидкой, которую хотите поставить">Расчётная цена</th>
            {!oz && <><th title="Оценка при текущей СПП с учётом округления базовой цены WB">Расчётная цена на витрине</th>
              <th title="Оценка витрины с текущими СПП и скидкой WB Клуба">Цена для покупателя WB Клуба</th></>}
            {send && lab.can_edit && <th>Отправка в WB</th>}
            <th title={`Что поставить в ${oz ? "Ozon" : "WB"} «до скидки» при текущей скидке`}>Новая цена до скидки</th>
            <th>С/ст закупа</th><th title={oz ? "Логистика + доставка + эквайринг Ozon на 1 проданную шт. (начисления за 28 дней; нет продаж — тарифы Ozon)" : "Логистика к клиенту за последнюю неделю, на 1 доставку"}>Логистика</th>
            <th title={oz ? "Комиссия Ozon: факт за 28 дней (комиссия / начислено за продажу); нет продаж — тариф FBO" : "Комиссия WB по предмету (оферта)"}>Комиссия</th><th>С/ст общая</th>
            <th>Маржа ₽ (онлайн)</th><th>Маржа % (онлайн)</th><th className="hl">Маржа ₽ (расчёт)</th><th className="hl">Маржа % (расчёт)</th><th>Δ маржи ₽</th>
          </tr></thead>
          <tbody>
            {!rows.length && <tr><td colSpan={24}>Нет товаров по выбранным фильтрам</td></tr>}
            {rows.map((r) => {
              const price = priceOf(r);
              const x = calc(r, oth, price);
              const changed = price != null && price !== r.online;
              const discountFactor = 100 - r.discount;
              const wbBase = changed && price != null && discountFactor > 0 ? Math.round(Math.round(price * 100) / discountFactor) : null;
              const seller = wbBase == null ? r.online : wbBase * discountFactor / 100;
              const comparable = r.spp_matches && r.show_spp != null && r.show_spp >= 0 && r.show_spp < 100;
              const store = comparable && seller != null ? (changed ? seller * (1 - r.show_spp! / 100) : r.show_price ?? null) : null;
              const club = store != null && r.club_price != null && r.online != null && r.online > 0 ? store * r.club_price / r.online : null;
              const d = x.R != null && x.P != null && changed ? x.R - x.P : null;
              return (
                <tr key={r.nm_id} className={changed ? "picked" : ""}>
                  <td className="sx c0">{r.photo && <img src={r.photo} className="thumb" alt="" loading="lazy" />}</td>
                  <td className="sx c1" title={r.title || ""}><b>{r.vendor_code}</b><div className="hint">{r.nm_id} · {(r.title || "").slice(0, 30)}</div></td>
                  <td className="n">{m(r.stock)}</td><td className="n">{m(r.base_price)}</td><td className="n">{r.discount ? nf2.format(r.discount) : ""}</td>
                  <td className="n">{m(r.online)}</td>
                  {!oz && <><td className="n" title={r.show_at ? "Проверено " + new Date(r.show_at).toLocaleString("ru-RU") : "Нет данных витрины (нет остатка или ещё не проверяли)"}>{m(r.show_price ?? null)}</td>
                    <td className="n">{r.show_spp == null ? "" : nf2.format(r.show_spp) + " %"}</td></>}
                  <td className="n hl">
                    <input className="price-in" disabled={!lab.can_edit} placeholder={r.online == null ? "" : nf.format(r.online)}
                      value={typed[r.nm_id] ?? (r.draft == null ? "" : String(r.draft))}
                      onChange={(e) => setTyped((s) => ({ ...s, [r.nm_id]: e.target.value }))} onBlur={() => save(r)}
                      onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                        if (e.key === "Escape") setTyped((s) => { const n = { ...s }; delete n[r.nm_id]; return n; }); }}
                      title={r.draft_by ? `Задал(а): ${r.draft_by}, ${new Date(r.draft_at!).toLocaleString("ru-RU")}` : "Пусто — считаем по онлайн-цене"} />
                  </td>
                  {!oz && <><td className="n">{money(store)}</td><td className="n">{money(club)}
                    {r.club_price != null && <small className="hint" style={{display:"block"}}>До СПП сейчас {money(r.club_price)}</small>}</td></>}
                  {send && lab.can_edit && <td><PriceAction key={`${r.nm_id}:${price}:${r.base_price}:${r.discount}`} shop={shop} row={r}
                    price={price} pending={lab.pending?.[r.nm_id]} reload={load} disabled={lab.write_reason} update={value => setLab(current => current && ({
                      ...current, pending: {...current.pending, [r.nm_id]: value}}))} /></td>}
                  <td className="n">{changed ? m(oz ? x.F : wbBase) : ""}</td>
                  <td className="n">{r.cost == null ? <span className="warn">нет</span> : m(r.cost)}</td>
                  <td className="n">{r.logistics == null ? "" : nf2.format(r.logistics)}</td><td className="n">{p(r.commission)}</td>
                  <td className="n">{m(x.N)}</td>
                  <td className={"n" + (x.P != null && x.P < 0 ? " down" : "")}>{m(x.P)}</td><td className="n">{p(x.O)}</td>
                  <td className={"n hl" + (x.R != null && x.R < 0 ? " down" : "")}>{m(x.R)}</td><td className="n hl">{p(x.Q)}</td>
                  <td className={"n" + (d == null ? "" : d > 0 ? " up" : d < 0 ? " down" : "")}>{d == null ? "" : (d > 0 ? "+" : "") + nf.format(d)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
