import { useRef, useState } from "react";

type Preview = { kind:string; title:string; day:string; positions:number; detail:string; duplicate:boolean; applied:boolean };

export function DetmirFiles({shop,canEdit,rows,onSave}:{shop:number;canEdit:boolean;rows?:Record<string,unknown>[];onSave:()=>void}) {
  const picker = useRef<HTMLInputElement>(null);
  const [file,setFile] = useState<File|null>(null);
  const [day,setDay] = useState(()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Moscow"}).format(new Date()));
  const [preview,setPreview] = useState<Preview|null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");

  async function send(input:File, operation:"preview"|"apply", date:string) {
    setBusy(true);
    setError("");
    try {
      const query = new URLSearchParams({name:input.name,valid_from:date});
      const response = await fetch(`/api/shops/${shop}/detmir/files/${operation}?${query}`,{method:"POST",body:input});
      const result = await response.json();
      if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "Ошибка обработки файла");
      setPreview(result);
      if (operation === "apply") onSave();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="acc-box dm-file-panel">
    {canEdit ? <>
    <button type="button" disabled={busy} onClick={()=>picker.current?.click()}>Выбрать файл</button>
    <input ref={picker} hidden aria-label="Файл ДМ" type="file" accept=".xlsx,.csv" disabled={busy}
      onChange={e=>{
        const next=e.target.files?.[0] || null;
        e.target.value="";
        setFile(next); setPreview(null); setError("");
        if (next) void send(next,"preview",day);
      }}/>
    <p className="hint">Цены и скидки — XLSX или CSV. Комиссии и условия, УПД поставки и начальные остатки FBO — XLSX. Для тарифов товара можно загрузить таблицу с ID ДМ, категорией, отделом, подотделом, весом в кг и объёмом в литрах.</p>
    <a href={`/api/shops/${shop}/detmir/profile-template`} download>Скачать таблицу своих товаров для заполнения категорий и упаковки</a>
    {preview && <div>
      <b>{preview.title}</b> · {file?.name} · {preview.positions} поз.
      {["price","profile"].includes(preview.kind) && !preview.applied ? <p><label>Действует с <input type="date" value={day} disabled={busy}
        onChange={e=>{const value=e.target.value;if(value && file){setDay(value);void send(file,"preview",value);}}}/></label></p>
        : <p>Дата данных {preview.day.split("-").reverse().join(".")}</p>}
      <p>{preview.detail}</p>
      {preview.applied ? <strong role="status">Данные применены</strong>
        : !preview.duplicate && <button disabled={busy || !file || !!error} onClick={()=>file && void send(file,"apply",preview.day)}>Применить к магазину</button>}
    </div>}
    </> : <p className="hint">Загрузку файлов может выполнить редактор, администратор или владелец магазина.</p>}
    {busy && <p role="status">Обрабатываю файл…</p>}
    {error && <p role="alert" className="err">{error}</p>}
    <h3>История файлов</h3>
    {rows && (rows.length ? <div className="dm-history"><table><thead><tr>
      {["Файл","Тип","Дата действия","Позиций","Источник","Загружен, МСК"].map(label=><th key={label}>{label}</th>)}
    </tr></thead><tbody>{rows.map((row,i)=><tr key={i}>
      {["file_name","kind","effective_day","positions","source","uploaded"].map(key=><td key={key}>{String(row[key] ?? "—")}</td>)}
    </tr>)}</tbody></table></div> : <p>Пока нет загруженных файлов.</p>)}
  </section>;
}
