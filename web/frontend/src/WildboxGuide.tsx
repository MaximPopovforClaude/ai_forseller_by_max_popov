import { useEffect, useRef, useState } from "react";
import { http } from "./api";

type Receipt = { status: string; http?: number; at: string };
type Method = { name: string; fields: { name: string; required: boolean }[]; sample: Record<string, unknown> | null; last: Receipt | null };
type Plan = { revision: string; total: number; pending: boolean; methods: Method[] };

const statuses: Record<string, string> = {
  ok: "Получен ответ", empty: "Получен пустой результат", denied: "Wildbox отклонил доступ",
  limit: "Достигнут лимит Wildbox", network: "Нет ответа по сети", rejected: "Запрос отклонён или ответ не распознан",
};

export function WildboxGuide({ wsId }: { wsId: number }) {
  const url = `/api/workspaces/${wsId}/wildbox/guide`;
  const [plan, setPlan] = useState<Plan | null>(null);
  const [method, setMethod] = useState("");
  const [args, setArgs] = useState("{}");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef(true);
  const working = useRef(false);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const selected = plan?.methods.find(m => m.name === method);
  const select = (m?: Method) => { setMethod(m?.name || ""); setArgs(JSON.stringify(m?.sample || {}, null, 2)); };
  const run = async (fn: () => Promise<void>) => {
    if (working.current) return;
    working.current = true; setBusy(true);
    try { await fn(); } catch (e) { if (active.current) setMessage((e as Error).message); }
    finally { working.current = false; if (active.current) setBusy(false); }
  };
  const describe = (r: Receipt) => (statuses[r.status] || r.status) + (r.http ? ` (HTTP ${r.http})` : "");
  const read = (p: Plan, m: Method, attempt: string, args?: Record<string, unknown>) =>
    http.post<Receipt>(url + "/check", { revision: p.revision, method: m.name, attempt, args });
  const batch = () => run(async () => {
    setMessage("Запрашиваю текущий каталог Wildbox…");
    const p = await http.post<Plan>(url + "/refresh", {});
    if (!active.current) return;
    setPlan(p); select(p.methods.find(m => m.sample === null) || p.methods[0]);
    if (p.pending) { setMessage("Справочник сохранён. Для проверки отчётов активируйте сохранённую ссылку Wildbox."); return; }
    const automatic = p.methods.filter(m => m.sample !== null);
    const queue = automatic.filter(m => !m.last || !["ok", "empty"].includes(m.last.status)
      || Date.now() - Date.parse(m.last.at) >= 86400000);
    const attempt = crypto.randomUUID();
    let confirmed = 0;
    let empty = 0;
    let failed = 0;
    for (const [index, m] of queue.entries()) {
      if (!active.current) return;
      setMessage(`Проверяется ${m.name} · ${index + 1} из ${queue.length}`);
      const r = await read(p, m, attempt);
      if (!active.current) return;
      if (r.status === "ok") confirmed++;
      else if (r.status === "empty") empty++;
      else failed++;
      if (r.http === 401 || ["limit", "network"].includes(r.status)) {
        setMessage(`${m.name} — ${describe(r)}. Проверка остановлена. Результаты сохранены в справочнике.`); return;
      }
    }
    if (active.current) setMessage(`Объявлено методов: ${p.total}. Разрешено для чтения: ${p.methods.length}. В этом проходе с ответом: ${confirmed}, с пустым результатом: ${empty}, с ошибкой: ${failed}. Уже проверено за сутки: ${automatic.length - queue.length}. Требуют своих параметров: ${p.methods.length - automatic.length}.`);
  });
  const manual = () => run(async () => {
    if (!selected || !plan) return;
    let values;
    try { values = JSON.parse(args); } catch { throw Error("Введите параметры метода в формате JSON"); }
    if (!values || typeof values !== "object" || Array.isArray(values)) throw Error("Параметры должны быть объектом JSON");
    setMessage(`Проверяется ${selected.name}…`);
    const r = await read(plan, selected, crypto.randomUUID(), values);
    if (active.current) setMessage(`${selected.name} — ${describe(r)}`);
  });
  return <div>
    <p><a href={url} target="_blank" rel="noopener noreferrer">Открыть справочник методов Wildbox</a>
      {" · "}<a href={url + "?download=true"}>Скачать TXT</a></p>
    <button disabled={busy} onClick={batch}>Проверить методы Wildbox</button>
    <div className="hint">Пока открыта вкладка, отчёты проверяются по очереди. Успешные вызовы за последние 24 часа пропускаются. Результат каждого запроса сохраняется.</div>
    {message && <p role="status">{message}</p>}
    {!!plan?.methods.length && <details><summary>Проверить метод со своими параметрами</summary>
      <label>Метод <select value={method} disabled={busy} onChange={e => select(plan.methods.find(m => m.name === e.target.value))}>
        {plan.methods.map(m => <option key={m.name}>{m.name}</option>)}</select></label>
      <div className="hint">{selected?.sample && "schema_name" in selected.sample
        ? "Поля вызова 100MC — schema_name и params." : "Обязательные поля — " + (selected?.fields.filter(f => f.required).map(f => f.name).join(", ") || "не указаны")}</div>
      <label>Параметры JSON <textarea value={args} onChange={e => setArgs(e.target.value)} disabled={busy} rows={3} /></label>
      <button onClick={manual} disabled={busy || !selected}>Проверить выбранный метод</button>
    </details>}
  </div>;
}
