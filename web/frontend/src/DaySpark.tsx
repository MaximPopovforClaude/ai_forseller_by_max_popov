import { useState } from "react";

const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const dateLabel = (iso: string) => iso.split("-").reverse().join(".");

export function DaySpark({ vals, dates, label, unit, color, kind = "bar", w = 128, h = 40 }: {
  vals: (number | null)[]; dates: string[]; label: string; unit: string; color: string;
  kind?: "bar" | "line"; w?: number; h?: number;
}) {
  const [active, setActive] = useState<{ index: number; left: number; top: number } | null>(null);
  const known = vals.filter((v): v is number => v != null && Number.isFinite(v));
  const lo = Math.min(...known, ...(kind === "bar" || !known.length ? [0] : []));
  const hi = Math.max(...known, ...(kind === "bar" || !known.length ? [0] : []));
  const y = (v: number) => h - 3 - (v-lo) / (hi-lo || 1) * (h-6);
  const step = w / (vals.length || 1);
  function select(index: number, box: DOMRect) {
    if (!vals.length) return;
    index = Math.max(0, Math.min(vals.length-1, index));
    setActive({ index, left: Math.max(4, Math.min(window.innerWidth-220, box.left + (index+.5)*box.width/vals.length)),
      top: box.top > 74 ? box.top-68 : box.bottom+4 });
  }
  const i = active?.index ?? -1, v = vals[i];
  const period = dates[i]?.split("/").map(dateLabel).join(" – ");
  return <>
    <svg className="rnp-spark day-spark" width={w} height={h} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none"
      tabIndex={vals.length ? 0 : undefined} role="img" aria-label={label} onBlur={() => setActive(null)}
      onFocus={e => select(0, e.currentTarget.getBoundingClientRect())} onPointerLeave={() => setActive(null)}
      onPointerMove={e => { const box = e.currentTarget.getBoundingClientRect();
        if (box.width) select(Math.floor((e.clientX-box.left)*vals.length/box.width), box); }}
      onKeyDown={e => {
        if (e.key === "Escape") { setActive(null); return; }
        if (!["ArrowLeft","ArrowRight","Home","End"].includes(e.key)) return;
        e.preventDefault();
        select(e.key === "Home" ? 0 : e.key === "End" ? vals.length-1 : i + (e.key === "ArrowRight" ? 1 : -1), e.currentTarget.getBoundingClientRect());
      }}>
      <rect width={w} height={h} fill="transparent" />
      {vals.map((n,j) => {
        if (n == null || !Number.isFinite(n)) return null;
        if (kind === "bar") return <rect key={j} x={j*step+.5} width={Math.max(1,step-1)} y={Math.min(y(n),y(0))}
          height={Math.max(1,Math.abs(y(n)-y(0)))} fill={n<0 ? "#dc2626" : color} />;
        const prev = vals[j-1];
        return <g key={j}>{prev != null && Number.isFinite(prev) && <line x1={(j-.5)*step} y1={y(prev)} x2={(j+.5)*step} y2={y(n)} stroke={color} strokeWidth={1.4} />}
          <circle cx={(j+.5)*step} cy={y(n)} r={1.2} fill={color} /></g>;
      })}
      {active && <line x1={(i+.5)*step} x2={(i+.5)*step} y2={h} stroke="currentColor" opacity=".6" />}
    </svg>
    {active && <span className="day-spark-tip" role="tooltip" style={{ left: active.left, top: active.top }}>
      {label}<br />{period || "Дата неизвестна"} · <b>{v == null || !Number.isFinite(v) ? "Нет данных" : number.format(unit === "%" ? v*100 : v) + " " + unit}</b>
    </span>}
  </>;
}
