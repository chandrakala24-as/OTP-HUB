import { useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { axisTick, bucketLabel, fullCount, hourLabel, shortDate } from "../../format";
import { LineKey } from "./ChartCard";
import { niceTicks, textWidth, useWidth } from "./useWidth";

export interface LineSeries {
  key: string;
  label: string;
  color: string;
  values: number[];
}

/** Multi-series line chart: 2px lines, hairline grid, crosshair + one tooltip for every series,
 *  direct end labels (leader lines when they would collide), keyboard-navigable.
 *  partialLast: the last bucket is still in progress, so its segment is dashed and read "so far". */
export function LineChart({ x, series, unit, height = 260, ariaLabel, partialLast = false }: {
  x: string[];
  series: LineSeries[];
  unit: "hour" | "day";
  height?: number;
  ariaLabel: string;
  partialLast?: boolean;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const width = useWidth(wrapRef);
  const [hover, setHover] = useState<number | null>(null);
  const n = x.length;
  const partial = partialLast && n >= 2;
  const soFar = (i: number) => (partial && i === n - 1 ? " so far" : "");
  const pointLabel = (i: number) => `${bucketLabel(x[i], unit)}${partial && i === n - 1 ? " (so far)" : ""}`;

  const endLabels = series.map((s) => {
    const last = s.values[n - 1] ?? 0;
    return { key: s.key, value: fullCount(last), name: s.label.toLowerCase() + soFar(n - 1), color: s.color, raw: last };
  });
  const labelWidth = Math.max(...endLabels.map((l) => textWidth(`${l.value} ${l.name}`)), 40);
  // On narrow screens the end labels would crowd out the plot; the legend still names each line.
  const showEndLabels = Math.ceil(labelWidth) + 26 <= width * 0.3;
  const m = { top: 14, right: showEndLabels ? Math.ceil(labelWidth) + 26 : 12, bottom: 30, left: 48 };
  const w = Math.max(width - m.left - m.right, 40);
  const h = height - m.top - m.bottom;

  const maxVal = Math.max(1, ...series.flatMap((s) => s.values));
  const ticks = niceTicks(maxVal, 4);
  const yMax = ticks[ticks.length - 1];
  const xAt = (i: number) => (n <= 1 ? w / 2 : (i / (n - 1)) * w);
  const yAt = (v: number) => h - (v / yMax) * h;

  // X labels: as many as fit without touching.
  const xLabels = useMemo(() => {
    if (!n) return [];
    const fmt = (iso: string) => (unit === "hour" ? hourLabel(iso) : shortDate(iso));
    const maxCount = Math.max(2, Math.floor(w / 76));
    const step = Math.max(1, Math.ceil(n / maxCount));
    const out: { i: number; text: string }[] = [];
    for (let i = n - 1; i >= 0; i -= step) out.push({ i, text: fmt(x[i]) });
    return out.reverse();
  }, [n, w, unit, x]);

  // End labels: nudge apart if closer than 16px and connect with a leader line.
  const placed = useMemo(() => {
    const items = endLabels.map((l) => ({ ...l, lineY: yAt(l.raw), y: yAt(l.raw) })).sort((a, b) => a.y - b.y);
    for (let i = 1; i < items.length; i++) {
      if (items[i].y - items[i - 1].y < 16) items[i].y = items[i - 1].y + 16;
    }
    const overflow = items.length ? items[items.length - 1].y - h : 0;
    if (overflow > 0) items.forEach((it) => (it.y -= overflow));
    return items;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(endLabels), h, yMax]);

  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - rect.left;
    const i = n <= 1 ? 0 : Math.round((px / rect.width) * (n - 1));
    setHover(Math.min(n - 1, Math.max(0, i)));
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!n) return;
    if (e.key === "ArrowLeft") setHover((v) => Math.max(0, (v ?? n - 1) - 1));
    else if (e.key === "ArrowRight") setHover((v) => Math.min(n - 1, (v ?? n - 1) + 1));
    else if (e.key === "Home") setHover(0);
    else if (e.key === "End") setHover(n - 1);
    else return;
    e.preventDefault();
  };

  const tooltipLeft = hover === null ? 0 : m.left + xAt(hover) + 14;
  const flip = hover !== null && tooltipLeft + 190 > width;

  return (
    <div
      ref={wrapRef}
      style={{ position: "relative" }}
      tabIndex={0}
      role="group"
      aria-label={`${ariaLabel}. Use the left and right arrow keys to read values.`}
      onKeyDown={onKey}
      onFocus={() => setHover((v) => v ?? n - 1)}
      onBlur={() => setHover(null)}
    >
      <svg className="chart-svg" width={width} height={height} aria-hidden="true">
        <g transform={`translate(${m.left},${m.top})`}>
          {ticks.map((t) => (
            <g key={t} transform={`translate(0,${yAt(t)})`}>
              <line x1={0} x2={w} stroke={t === 0 ? "var(--axis)" : "var(--grid)"} strokeWidth={1} shapeRendering="crispEdges" />
              <text x={-8} dy="0.32em" textAnchor="end" fontSize={11.5} fill="var(--ink-2)" className="num">
                {axisTick(t, yMax)}
              </text>
            </g>
          ))}
          {xLabels.map(({ i, text }) => (
            <text key={i} x={xAt(i)} y={h + 20} textAnchor={i === n - 1 ? "end" : i === 0 ? "start" : "middle"} fontSize={11.5} fill="var(--ink-2)">
              {text}
            </text>
          ))}
          {series.map((s) => {
            const path = (from: number, to: number) =>
              s.values.slice(from, to + 1).map((v, j) => `${j ? "L" : "M"}${xAt(from + j).toFixed(1)},${yAt(v).toFixed(1)}`).join("");
            return (
              <g key={s.key}>
                <path d={path(0, partial ? n - 2 : n - 1)} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
                {partial && <path d={path(n - 2, n - 1)} fill="none" stroke={s.color} strokeWidth={2} strokeDasharray="3 4" strokeLinecap="round" />}
              </g>
            );
          })}
          {/* End markers + direct labels (text in ink tokens; identity from the dot) */}
          {n > 0 &&
            placed.map((p) => (
              <g key={p.key}>
                <circle cx={xAt(n - 1)} cy={p.lineY} r={4} fill={p.color} stroke="var(--surface)" strokeWidth={2} />
                {showEndLabels && Math.abs(p.y - p.lineY) > 1 && (
                  <line x1={xAt(n - 1) + 6} y1={p.lineY} x2={xAt(n - 1) + 14} y2={p.y} stroke="var(--axis)" strokeWidth={1} />
                )}
                {showEndLabels && (
                  <text x={xAt(n - 1) + 16} y={p.y} dy="0.32em" fontSize={12.5}>
                    <tspan fill="var(--ink)" fontWeight={600} className="num">{p.value}</tspan>
                    <tspan fill="var(--ink-2)"> {p.name}</tspan>
                  </text>
                )}
              </g>
            ))}
          {hover !== null && (
            <g pointerEvents="none">
              <line x1={xAt(hover)} x2={xAt(hover)} y1={0} y2={h} stroke="var(--axis)" strokeWidth={1} />
              {series.map((s) => (
                <circle key={s.key} cx={xAt(hover)} cy={yAt(s.values[hover] ?? 0)} r={4} fill={s.color} stroke="var(--surface)" strokeWidth={2} />
              ))}
            </g>
          )}
          <rect
            width={w}
            height={h}
            fill="transparent"
            onPointerMove={onMove}
            onPointerLeave={() => setHover(null)}
            style={{ cursor: "crosshair" }}
          />
        </g>
      </svg>
      <div className="sr-only" aria-live="polite">
        {hover !== null && n > 0
          ? `${pointLabel(hover)}: ${series.map((s) => `${fullCount(s.values[hover] ?? 0)} ${s.label.toLowerCase()}`).join(", ")}`
          : ""}
      </div>
      {hover !== null && n > 0 && (
        <div
          className="chart-tooltip"
          style={{ left: flip ? undefined : tooltipLeft, right: flip ? width - (m.left + xAt(hover)) + 14 : undefined, top: m.top }}
        >
          <div className="tt-head">{pointLabel(hover)}</div>
          {series.map((s) => (
            <div className="tt-row" key={s.key}>
              <LineKey color={s.color} />
              <strong>{fullCount(s.values[hover] ?? 0)}</strong>
              <span>{s.label.toLowerCase()}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** 12-point sparkline in the de-emphasis grey; the current period's end-dot in the accent. */
export function Sparkline({ values, label }: { values: number[]; label: string }) {
  const W = 84;
  const H = 30;
  const pad = 6;
  const pts = values.slice(-12);
  if (pts.length < 2) return null;
  const max = Math.max(1, ...pts);
  const xAt = (i: number) => pad + (i / (pts.length - 1)) * (W - 2 * pad);
  const yAt = (v: number) => H - pad - (v / max) * (H - 2 * pad);
  return (
    <svg width={W} height={H} role="img" aria-label={label}>
      <path
        d={pts.map((v, i) => `${i ? "L" : "M"}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`).join("")}
        fill="none"
        stroke="var(--axis)"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx={xAt(pts.length - 1)} cy={yAt(pts[pts.length - 1])} r={4} fill="var(--series-1)" stroke="var(--surface)" strokeWidth={2} />
    </svg>
  );
}
