import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

type Detail = {
  known: number; total: number | null; value: number | null; pct: number | null;
  period: [string, string];
  reasons: { label: string }[];
  examples: { nm_id: number; day: string; orders: number; missing: string[] }[];
};

const whole = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const percent = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const day = (s: string) => s.split("-").reverse().join(".");

export function profitLabel(d: Detail, fmt: string) {
  if (fmt === "pct") return d.pct == null ? "—*" : percent.format(d.pct * 100) + " %*";
  return d.value == null ? "—*" : whole.format(d.value) + "*";
}

function ProfitDialog({ detail: d, heading, close }: { detail: Detail; heading: string; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current;
    node?.showModal();
    return () => node?.close();
  }, []);
  const dates = Array.from(new Set(d.period)).map(day).join(" – ");
  const costMissing = d.reasons.some(r => r.label.includes("себестоимость"));
  return createPortal(
    <dialog className="order-profit-info" ref={ref} aria-label="Прибыль по заказам" onCancel={close}
      onClick={e => { e.stopPropagation(); if (e.target === e.currentTarget) close(); }}>
      <section>
        <div className="modal-h"><b>Прибыль по заказам · {heading}</b>
          <button type="button" className="x" aria-label="Закрыть" onClick={close}>✕</button>
        </div>
        <p>Период расчёта {dates}</p>
        {d.value != null && <strong>{whole.format(d.value)} ₽{d.pct != null ? " · " + percent.format(d.pct * 100) + " %" : ""}</strong>}
        {d.total != null && <p>Учтено {whole.format(d.known)} из {whole.format(d.total)} заказов за период.</p>}
        {d.value == null ? <p>Для расчёта прибыли пока недостаточно данных.</p> :
          <p>Сумма после налога и процент учитывают только товары за дни с полными данными. Расходы по пропущенным позициям тоже исключены.</p>}
        <b>Чего не хватает</b>
        <ul>{d.reasons.map(item => <li key={item.label}>{item.label}</li>)}</ul>
        {!!d.examples.length && <>
          <b>Примеры пропусков по дням</b>
          {d.examples.map(x => <p key={x.nm_id}>{day(x.day)} · WB <b data-screen-field="nm_id">{x.nm_id}</b>
            {" · "}{whole.format(x.orders)} шт.<br />Нужны данные ({x.missing.join(", ")}).</p>)}
        </>}
        {costMissing && <p>Во вкладке «Себестоимость» проверь сумму и дату начала действия. Себестоимость должна действовать на дату заказа.</p>}
      </section>
    </dialog>, document.body);
}

export function OrderProfitCell({ detail, heading, format }: { detail: Detail; heading: string; format: string }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="order-profit-part" title="Показать охват расчёта и недостающие данные"
      onClick={e => { e.stopPropagation(); setOpen(true); }}>{profitLabel(detail, format)}</button>
    {open && <ProfitDialog detail={detail} heading={heading} close={() => setOpen(false)} />}
  </>;
}
