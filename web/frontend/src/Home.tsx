import type { TabData } from "./api";
import { rowDir } from "./trend";

const nf = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });

function fmt(v: unknown, f: string) {
  if (v == null) return "Нет данных";
  const n = Number(v);
  return f === "pct" ? nf1.format(n * 100) + " %" : nf.format(n) + (f === "money" ? " ₽" : "");
}

type ProfitCoverage = {
  known: number; total: number; value: number | null;
  reasons: { label: string; products: number }[];
  examples: { nm_id: number; orders: number; missing: string[] }[];
};

function dayValue(value: unknown, format: string, coverage?: ProfitCoverage) {
  if (value != null || coverage?.value == null) return fmt(value, format);
  return <>{fmt(coverage.value, format)}<small className="home-partial">Частично · {coverage.known} из {coverage.total} заказов</small></>;
}

/** Главная магазина: карточки ключевых показателей — сегодня (неполный день), вчера, позавчера. */
export function Home({ data, hideChg = false }: { data: TabData; hideChg?: boolean }) {
  const [, c1, c2, c3] = data.columns;
  return (
    <div className="home">
      {data.rows.map((r) => {
        const y = Number(r.D ?? 0), y2 = Number(r.F ?? 0);
        const ch = r.fmt === "pct" ? (y - y2) * 100 : y2 ? (y / y2 - 1) * 100 : 0;
        const coverage = r.profit_coverage as Partial<Record<"C" | "D" | "F", ProfitCoverage>> | undefined;
        const gaps = Array.isArray(r.gaps) ? r.gaps : [];
        return (
          <div key={String(r.label)} className="card">
            <div className="card-t">{String(r.label)}</div>
            <div className="card-v">{dayValue(r.D, String(r.fmt), coverage?.D)}<span className="card-s">{c2.title}</span></div>
            <div className="card-row">
              <span>{c1.title}: <b>{dayValue(r.C, String(r.fmt), coverage?.C)}</b></span>
              <span>{c3.title}: <b>{dayValue(r.F, String(r.fmt), coverage?.F)}</b></span>
            </div>
            {(gaps.length > 0 || (coverage && Object.keys(coverage).length > 0)) && <details className="hint"><summary>Чего не хватает для расчёта</summary>
              {gaps.map(line => <div key={String(line)}>{String(line)}</div>)}
              {coverage && <>
                {Object.values(coverage).some(day => day?.value != null) && <p>Частичная сумма учитывает расходы вошедших в расчёт товаров. Процент выкупа взят по той же выборке, что и на дашборде.</p>}
                {([["D", c2], ["C", c1], ["F", c3]] as const).map(([field, col]) => {
                  const day = coverage[field];
                  if (!day) return null;
                  return <div key={field}><b>{col.title}</b><div>Заказов с полными данными {day.known} из {day.total}.</div>
                    {day.reasons.map(reason => <div key={reason.label}>{reason.label} · артикулов {reason.products}</div>)}
                    {day.examples.length > 0 && <div>Артикулы с пропусками (до 5 по числу заказов)</div>}
                    {day.examples.map(item => <div key={item.nm_id}><span data-screen-field="nm_id">{item.nm_id}</span> · заказов {item.orders} · {item.missing.join(", ")}</div>)}
                  </div>;
                })}
              </>}</details>}
            {!hideChg && r.D != null && r.F != null && y2 !== 0 && <div className={ch * (rowDir(String(r.label)) || 1) >= 0 ? "up" : "down"}>{ch >= 0 ? "▲" : "▼"} {nf1.format(Math.abs(ch))}{r.fmt === "pct" ? " п.п." : " %"} к позавчера</div>}
          </div>
        );
      })}
      <div className="hint">{data.hint ? String(data.hint) : data.ozon ? "Расчёт — как в Version2 «По дням». Продажи и прибыль Ozon дописывает по начислениям с задержкой в 1–2 дня."
        : `${data.columns[0].title}. Формулы — как в 5#Дашборд (прибыль по заказам — с % выкупа за 4 недели).`}</div>
    </div>
  );
}
