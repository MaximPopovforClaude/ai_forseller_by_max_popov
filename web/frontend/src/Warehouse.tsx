import { useEffect, useMemo, useRef, useState } from "react";
import { AgGridReact } from "ag-grid-react";
import type { ColDef, ColGroupDef, INumberFilterParams, Theme } from "ag-grid-community";
import { http } from "./api";

type Qty = number | null;
type Stock = { nm_id:number; vendor_code:string|null; title:string|null; seller:Qty; stock:Qty; outbound:Qty; inbound:Qty;
  orders:Qty; buyout:Qty; missing:Qty; avg:Qty; own:Qty };
const defaults = { horizon:28, season:1, color:true, low:7, high:60, plan:14, urgent:7, excess:60, order:30,
  planText:"Запланировать поставку", urgentText:"Срочно поставить товар (+ поднять цены)", excessText:"Ускорять продажи!", orderText:"Заказать партию" };
type Settings = typeof defaults;
export function calculate(row:Stock, cfg:Settings) {
  const {stock,inbound,outbound,buyout,avg,own} = row;
  const demand = avg === null ? null : avg*cfg.season;
  const have = stock===null || inbound===null || outbound===null || (outbound>0 && buyout===null) ? null :
    stock+inbound+outbound*(1-(buyout??0));
  const days = demand && demand>0 && have!==null ? have/demand : null;
  const supply = demand===null || have===null ? null : Math.max(0, Math.round(cfg.horizon*demand-have));
  const result:string[] = [];
  if(days!==null) {
    if(days<cfg.urgent) result.push(cfg.urgentText);
    else if(days<cfg.plan) result.push(cfg.planText);
    else if(days>cfg.excess) result.push(cfg.excessText);
    if (own != null && demand && have !== null && (have + own) / demand < cfg.order) {
      result.push(cfg.orderText);
    }
  }
  return {...row,days,supply,result:result.join(" · ")};
}
type StockRow = ReturnType<typeof calculate>;
type Column = ColDef<StockRow>;

const whole = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const tenths = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const textOrder = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });

const numberFilter: INumberFilterParams = {
  allowedCharPattern: "\\d.,\\-",
  numberParser: text => {
    if (!text?.trim()) return null;
    const value = Number(text.replace(",", "."));
    return Number.isFinite(value) ? value : null;
  },
};
const baseColumn: Column = {
  sortable: true, resizable: true, floatingFilter: true, minWidth: 110,
  wrapHeaderText: true, autoHeaderHeight: true, filter: "agTextColumnFilter",
  getQuickFilterText: () => "",
};
const localeText = {
  filterOoo: "Фильтр…", textFilter: "Текстовый фильтр", numberFilter: "Числовой фильтр",
  contains: "Содержит", notContains: "Не содержит", equals: "Равно", notEqual: "Не равно",
  startsWith: "Начинается с", endsWith: "Заканчивается на", blank: "Пусто", notBlank: "Заполнено",
  greaterThan: "Больше", lessThan: "Меньше", inRange: "В диапазоне", inRangeStart: "От", inRangeEnd: "До",
  greaterThanOrEqual: "Больше или равно", lessThanOrEqual: "Меньше или равно",
  andCondition: "И", orCondition: "ИЛИ", resetFilter: "Сбросить", clearFilter: "Очистить",
  noRowsToShow: "Нет товаров в выборке", noMatchingRows: "Нет товаров по выбранным фильтрам",
};

function metric(field: keyof StockRow, headerName: string, extra: Column = {}): Column {
  return {
    field, headerName, width: 122, cellDataType: "number", useValueFormatterForExport: false,
    type: "rightAligned", filter: "agNumberColumnFilter", filterParams: numberFilter,
    valueFormatter: ({ value }) => {
      if (value == null) return "—";
      return (value !== 0 && Math.abs(value) < 1 ? tenths : whole).format(value);
    },
    // Unknown stocks stay at the bottom in both directions.
    comparator: (a, b, _rowA, _rowB, descending) =>
      a == null || b == null ? (Number(a == null) - Number(b == null)) * (descending ? -1 : 1) : a - b,
    ...extra,
  };
}

function productColumn(field: "vendor_code" | "nm_id" | "title", headerName: string, width: number): Column {
  return {
    field, headerName, width, cellDataType: "text",
    valueGetter: ({ data }) => data?.[field] == null ? "" : String(data[field]),
    valueFormatter: ({ value }) => value || "—",
    getQuickFilterText: ({ value }) => value || "",
    comparator: (a,b) => textOrder.compare(a,b),
    tooltipField: field === "nm_id" ? undefined : field,
    pinned: field === "vendor_code" ? "left" : undefined,
  };
}

function stockColumns(cfg: Settings): (Column | ColGroupDef<StockRow>)[] {
  return [
    productColumn("vendor_code", "Артикул продавца", 155),
    { headerName: "Карточка товара", children: [
      productColumn("nm_id", "Артикул WB", 135), productColumn("title", "Наименование", 220),
    ] },
    { headerName: "Остатки маркетплейса, шт", children: [
      metric("seller", "FBS"), metric("stock", "FBO"),
      metric("outbound", "В пути к клиенту"), metric("inbound", "В пути от клиента"),
    ] },
    { headerName: "Спрос за 28 дней", children: [
      metric("orders", "Заказы, шт"), metric("buyout", "Выкуп, %", {
        valueGetter: ({ data }) => data?.buyout == null ? null : data.buyout * 100,
      }), metric("missing", "Дней без остатка"), metric("avg", "Заказов в день при наличии", { width: 155 }),
    ] },
    { headerName: "Планирование поставки", children: [
      metric("days", "Дней запаса", { initialSort: "asc" }),
      metric("supply", "К поставке, шт", { cellClassRules: {
        "warehouse-low": ({ data }) => cfg.color && data?.days != null && data.days < cfg.low,
        "warehouse-high": ({ data }) => cfg.color && data?.days != null && data.days >= cfg.low && data.days > cfg.high,
      } }),
      metric("own", "Остатки свой склад, шт"),
      { field: "result", headerName: "Вывод", width: 285, wrapText: true, autoHeight: true,
        valueFormatter: ({ value }) => value || "—" },
    ] },
  ];
}
const rules = [["urgent","urgentText","При запасе меньше, дней"],["plan","planText","Планировать при запасе меньше, дней"],
  ["excess","excessText","При запасе больше, дней"],["order","orderText","Заказать при общем запасе меньше, дней"]] as const;
export function Warehouse({shop,selection,theme}:{shop:number;selection:string;theme:Theme}) {
  const key='warehouse-settings:'+shop;
  const [cfg,setCfg]=useState<Settings>(()=>{try{return {...defaults,...JSON.parse(localStorage.getItem(key)||"{}")};}catch{return defaults;}});
  const [rows,setRows]=useState<Stock[]|null>(null),[error,setError]=useState(""),[retry,setRetry]=useState(0);
  const [open,setOpen]=useState(false);
  const [search,setSearch]=useState("");
  const [columnFilters,setColumnFilters]=useState(false);
  const grid = useRef<AgGridReact<StockRow>>(null);
  const columns = useMemo(() => stockColumns(cfg), [cfg]);
  useEffect(()=>{let live=true; setError("");http.get<{rows:Stock[]}>('/api/shops/'+shop+'/warehouse').then(r=>{if(live)setRows(r.rows);})
    .catch(e=>{if(live)setError(e.message);});return ()=>{live=false;};},[shop,retry]);
  function change(patch:Partial<Settings>) {const next={...cfg,...patch};setCfg(next);try{localStorage.setItem(key,JSON.stringify(next));}catch{/* storage unavailable */}}
  function input(k:"horizon"|"season"|"low"|"high"|"urgent"|"plan"|"excess"|"order",title:string){
    return <label>{title} <input type="number" style={{width:"6em"}} min={k==="season"?0.01:1} step={k==="season"?0.01:1} value={cfg[k]}
      onChange={e=>{const n=e.target.valueAsNumber;if(Number.isFinite(n) && n>0 && (k==="season"||Number.isInteger(n)))change({[k]:n});}}/></label>;
  }
  const data=useMemo(()=>{
    const ids=new Set(selection.split(",").map(Number));
    return (rows??[]).filter(row=>!selection||ids.has(row.nm_id)).map(row=>calculate(row,cfg));
  },[rows,selection,cfg]);
  function resetFilters() {
    setSearch("");
    grid.current?.api?.setFilterModel(null);
  }
  return <section className="acc-box warehouse"><h2>Склад</h2><div className="rnp-bar">
    {input("horizon","Горизонт поставки, дней")}{input("season","Коэффициент сезонности")}
    <button aria-expanded={open} onClick={()=>setOpen(!open)}>Настройки блока</button></div>
    {open && <fieldset><legend>Настройки блока</legend>{input("horizon","Горизонт, дней")} {input("season","Сезонность")}
      <p><label><input type="checkbox" checked={cfg.color} onChange={e=>change({color:e.target.checked})}/>Подсветка потребности</label>{" "}
      {input("low","Оранжевый при запасе меньше")} {input("high","Красный при запасе больше")}</p>
      {rules.map(([days,msg,title])=><p key={days}>{input(days,title)} <label>Вывод <input value={cfg[msg]} onChange={e=>change({[msg]:e.target.value})}/></label></p>)}</fieldset>}
    {error?<p role="alert">{error} <button onClick={()=>setRetry(retry+1)}>Повторить</button></p>:!rows?<p>Загружаю остатки…</p>:
    <><p className="hint">Доступный запас включает FBO, возвраты в пути и ожидаемые невыкупы. Собственный склад пока без загрузки.</p>
    <div className="rnp-bar warehouse-filters">
      <input type="search" aria-label="Поиск по артикулу или наименованию" placeholder="Артикул или наименование"
        value={search} onChange={event=>setSearch(event.target.value)} />
      <button disabled={!search && !columnFilters} onClick={resetFilters}>Сбросить фильтры</button>
    </div>
    <div className="warehouse-grid">
      <AgGridReact<StockRow> ref={grid} theme={theme} rowData={data} columnDefs={columns} defaultColDef={baseColumn}
        getRowId={({ data })=>String(data.nm_id)} quickFilterText={search} localeText={localeText}
        onFilterChanged={({ api })=>setColumnFilters(api.isColumnFilterPresent())}
        groupHeaderHeight={30} headerHeight={48} floatingFiltersHeight={36} rowHeight={38} enableCellTextSelection />
    </div></>}</section>;
}
