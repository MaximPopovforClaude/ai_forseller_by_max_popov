import { memo, useEffect, useRef, useState } from "react";

import { DaySpark } from "./DaySpark";

export type ActionChartData = { days: string[]; rows: Record<string, Record<string, (number | null)[]>>; price_label: string; note: string; error?: string };
const metrics = [["orders", "Заказы, шт.", "#2f3fd8"], ["buyouts", "Выкупы, шт.", "#d97706"],
  ["price_before_spp", "Цена до СПП, ₽", "#0891b2"],
  ["price_spp", "Цена с СПП, ₽", "#7c3aed"], ["ads", "Рекламный бюджет, ₽", "#dc2626"], ["profit", "Прибыль расчётная, ₽", "#16a34a"]];

/** SVG charts are mounted only near the viewport, so a large shop stays usable. */
export const ActionSparks = memo(function ActionSparks({ data, nm }: { data: ActionChartData | undefined; nm: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined" || !ref.current) return;
    const observer = new IntersectionObserver(entries => setVisible(entries[0].isIntersecting), { rootMargin: "300px" });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  const row = data?.rows?.[String(nm)];
  return <div ref={ref} className="action-sparks">
    {!data ? <span className="hint">Загрузка графиков…</span> : data.error ? <span className="hint">{data.error}</span> : !row ? <span className="hint">Нет истории для графиков</span> : visible && metrics.map(([key, title, color]) => {
      if (key === "price_before_spp" && !row.price_before_spp) return null;
      const label = key === "price_spp" ? data.price_label : title;
      return <div className="action-spark" key={key}><span>{label}</span>
        <DaySpark label={label} vals={data.days.map((_,i) => row[key]?.[i] ?? null)} dates={data.days} color={color}
          kind={key.startsWith("price_") ? "line" : "bar"} unit={key === "orders" || key === "buyouts" ? "шт." : "₽"} w={150} h={26} />
      </div>;
    })}
  </div>;
});
