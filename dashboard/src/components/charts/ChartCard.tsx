import { useState, type ReactNode } from "react";
import { Icon } from "../icons";

/** A chart container that owns its title, caption and the table-view twin. */
export function ChartCard({ title, subtitle, table, children, legend }: {
  title: string;
  subtitle?: ReactNode;
  table: ReactNode;
  children: ReactNode;
  legend?: ReactNode;
}) {
  const [asTable, setAsTable] = useState(false);
  return (
    <figure className="card chart-card" style={{ margin: 0 }}>
      <div className="card-head">
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <button className="btn btn-sm btn-ghost" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}>
          {asTable ? <Icon.chart size={14} /> : <Icon.table size={14} />}
          {asTable ? "Chart" : "Table"}
        </button>
      </div>
      {asTable ? (
        <div className="table-wrap">{table}</div>
      ) : (
        <>
          {legend && <div style={{ marginBottom: 10 }}>{legend}</div>}
          {children}
        </>
      )}
    </figure>
  );
}

export function LineKey({ color }: { color: string }) {
  return (
    <svg width="14" height="8" aria-hidden="true">
      <line x1="1" y1="4" x2="13" y2="4" stroke={color} strokeWidth="2" strokeLinecap="round" />
    </svg>
  );
}

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="legend">
      {items.map((item) => (
        <span className="legend-item" key={item.label}>
          <LineKey color={item.color} />
          {item.label}
        </span>
      ))}
    </div>
  );
}
