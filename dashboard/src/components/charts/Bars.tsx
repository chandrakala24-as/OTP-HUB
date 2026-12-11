import { useRef, useState, type CSSProperties, type ReactNode } from "react";
import { fullCount, percent } from "../../format";
import { Icon } from "../icons";
import { textWidth, useWidth } from "./useWidth";

interface TooltipRow {
  label: string;
  value: string;
}

function Tip({ rows, head, style }: { rows: TooltipRow[]; head: string; style: CSSProperties }) {
  return (
    <div className="chart-tooltip" style={style} role="presentation">
      <div className="tt-head">{head}</div>
      {rows.map((r) => (
        <div className="tt-row" key={r.label}>
          <strong>{r.value}</strong>
          <span>{r.label}</span>
        </div>
      ))}
    </div>
  );
}

/* --- Ranked horizontal bars: one series, one hue, value at the tip ------------------------ */

export interface BarRow {
  key: string;
  label: string;
  value: number;
  tooltip: TooltipRow[];
}

export function BarList({ rows, ariaLabel }: { rows: BarRow[]; ariaLabel: string }) {
  const [hover, setHover] = useState<string | null>(null);
  const max = Math.max(1, ...rows.map((r) => r.value));
  // Label column fits the longest label (13px text), within sensible bounds.
  const labelWidth = Math.min(180, Math.max(64, ...rows.map((r) => Math.ceil(textWidth(r.label, 13)) + 8)));
  return (
    <div role="list" aria-label={ariaLabel} style={{ position: "relative" }}>
      {rows.map((row) => {
        const ratio = row.value / max;
        const active = hover === row.key;
        return (
          <div
            key={row.key}
            role="listitem"
            className="bar-row"
            tabIndex={0}
            aria-label={`${row.label}: ${row.tooltip.map((t) => `${t.value} ${t.label}`).join(", ")}`}
            onPointerEnter={() => setHover(row.key)}
            onPointerLeave={() => setHover(null)}
            onFocus={() => setHover(row.key)}
            onBlur={() => setHover(null)}
            style={{ position: "relative", gridTemplateColumns: `${labelWidth}px 1fr` }}
          >
            <span className="bar-label">{row.label}</span>
            <span style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
              <span
                style={{
                  height: 14,
                  width: `calc((100% - 72px) * ${ratio})`,
                  minWidth: row.value > 0 ? 2 : 0,
                  background: "var(--series-1)",
                  borderRadius: "0 4px 4px 0",
                  filter: active ? "brightness(1.12)" : undefined,
                  flex: "none",
                }}
              />
              <span className="num" style={{ fontSize: 12.5, fontWeight: 600 }}>{fullCount(row.value)}</span>
            </span>
            {active && <Tip head={row.label} rows={row.tooltip} style={{ left: labelWidth + 14, bottom: "100%", marginBottom: 4 }} />}
          </div>
        );
      })}
    </div>
  );
}

/* --- Tall segmented bar: one whole split into <= 6 parts, status-coloured with icons --------- */

export interface Part {
  key: string;
  label: string;
  value: number;
  color: string;
  ink: string; // label colour inside the fill
  icon: keyof typeof Icon;
  iconColor: string;
}

export function SegmentedBar({ parts, ariaLabel }: { parts: Part[]; ariaLabel: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const width = useWidth(ref);
  const [hover, setHover] = useState<string | null>(null);
  const shown = parts.filter((p) => p.value > 0);
  const total = shown.reduce((a, p) => a + p.value, 0);
  const usable = width - Math.max(shown.length - 1, 0) * 2;
  let offset = 0;
  return (
    <div>
      <div ref={ref} className="segbar" role="list" aria-label={ariaLabel} style={{ position: "relative" }}>
        {total === 0 && <div className="segbar-block" style={{ flex: 1, background: "var(--grid)" }} />}
        {shown.map((p) => {
          const share = p.value / total;
          const label = percent(share);
          const blockWidth = share * usable;
          const fits = blockWidth >= textWidth(label) + 16;
          const left = offset;
          offset += blockWidth + 2;
          return (
            <div
              key={p.key}
              role="listitem"
              tabIndex={0}
              className="segbar-block"
              aria-label={`${p.label}: ${fullCount(p.value)} (${label})`}
              style={{ flex: `${p.value} 1 0`, background: p.color, color: p.ink }}
              onPointerEnter={() => setHover(p.key)}
              onPointerLeave={() => setHover(null)}
              onFocus={() => setHover(p.key)}
              onBlur={() => setHover(null)}
            >
              {fits ? label : ""}
              {hover === p.key && (
                <Tip
                  head={p.label}
                  rows={[
                    { label: "codes", value: fullCount(p.value) },
                    { label: "of the total", value: label },
                  ]}
                  style={{ left: Math.min(0, width - left - 170), top: "calc(100% + 6px)" }}
                />
              )}
            </div>
          );
        })}
      </div>
      <div className="legend" style={{ marginTop: 12 }}>
        {parts.map((p) => {
          const IconFn = Icon[p.icon];
          return (
            <span key={p.key} className="legend-item">
              <IconFn size={14} style={{ color: p.iconColor }} />
              {p.label}
            </span>
          );
        })}
      </div>
    </div>
  );
}

/* --- Meter list: one ratio per named row, bars aligned ------------------------------------ */

export interface MeterRow {
  key: string;
  name: string;
  sub: string;
  ratio: number | null;
}

export function MeterList({ rows, ariaLabel }: { rows: MeterRow[]; ariaLabel: string }) {
  return (
    <div role="list" aria-label={ariaLabel}>
      {rows.map((r) => (
        <div className="meter-row" role="listitem" key={r.key}>
          <div className="meter-name">
            <div>{r.name}</div>
            <small>{r.sub}</small>
          </div>
          <div
            className="meter-track"
            role="meter"
            aria-label={`${r.name} success rate`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={r.ratio === null ? undefined : Math.round(r.ratio * 100)}
          >
            <div className="meter-fill" style={{ width: `${Math.round((r.ratio ?? 0) * 100)}%` }} />
          </div>
          <div className="meter-figure">{percent(r.ratio)}</div>
        </div>
      ))}
    </div>
  );
}

/* --- Stat tile ----------------------------------------------------------------------------- */

export function StatTile({ label, value, delta, foot, trend }: {
  label: string;
  value: string;
  delta?: { text: string; tone: "good" | "bad" | "neutral"; direction: "up" | "down" | "flat" } | null;
  foot?: ReactNode;
  trend?: ReactNode;
}) {
  return (
    <div className="card stat">
      <div className="stat-label">{label}</div>
      <div className="spread" style={{ alignItems: "flex-end" }}>
        <div className="stat-value">{value}</div>
        {trend}
      </div>
      <div className="stat-foot">
        {delta ? (
          <span className={`delta ${delta.tone}`}>
            {delta.direction === "up" && <Icon.arrowUp size={13} />}
            {delta.direction === "down" && <Icon.arrowDown size={13} />}
            {delta.text}
          </span>
        ) : (
          <span />
        )}
        {foot && <span style={{ textAlign: "right" }}>{foot}</span>}
      </div>
    </div>
  );
}
