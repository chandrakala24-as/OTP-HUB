import { useEffect, useRef, useState, type ReactNode } from "react";
import type { RequestStatus } from "../types";
import { Icon } from "./icons";

export function Card({ title, subtitle, actions, children, className = "" }: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          <div>
            {title && <h2>{title}</h2>}
            {subtitle && <p>{subtitle}</p>}
          </div>
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageHead({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {actions && <div className="row">{actions}</div>}
    </header>
  );
}

/* Status: reserved status colours, always with an icon and a label. */
const STATUS: Record<string, { label: string; color: string; icon: keyof typeof Icon }> = {
  verified: { label: "Verified", color: "var(--good)", icon: "check" },
  delivered: { label: "Delivered", color: "var(--ink-2)", icon: "send" },
  sent: { label: "Sent", color: "var(--ink-2)", icon: "send" },
  pending: { label: "Queued", color: "var(--ink-2)", icon: "dots" },
  expired: { label: "Expired", color: "var(--warning)", icon: "clock" },
  failed: { label: "Failed", color: "var(--critical)", icon: "x" },
  locked: { label: "Locked", color: "var(--serious)", icon: "lock" },
  cancelled: { label: "Replaced", color: "var(--ink-2)", icon: "replace" },
  active: { label: "Active", color: "var(--good)", icon: "check" },
  suspended: { label: "Suspended", color: "var(--serious)", icon: "lock" },
  revoked: { label: "Removed", color: "var(--ink-2)", icon: "x" },
};

export function StatusBadge({ status }: { status: RequestStatus | string }) {
  const s = STATUS[status] ?? { label: status, color: "var(--ink-2)", icon: "dots" as const };
  const IconFn = Icon[s.icon];
  return (
    <span className="status">
      <IconFn size={15} style={{ color: s.color }} />
      {s.label}
    </span>
  );
}

export function Dialog({ title, onClose, children, wide = false }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input, select, button:not(.dialog-close)")?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title} ref={ref} style={wide ? { width: "min(720px, 100%)" } : undefined}>
        <div className="dialog-head">
          <h2>{title}</h2>
          <button className="btn btn-ghost btn-sm dialog-close" onClick={onClose} aria-label="Close">
            <Icon.close />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <>
      <div className="drawer-overlay" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label={title}>
        <div className="dialog-head">
          <h2>{title}</h2>
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <Icon.close />
          </button>
        </div>
        {children}
      </aside>
    </>
  );
}

export function CopyField({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="stack" style={{ gap: 8 }}>
      <div className="secret">{value}</div>
      <div>
        <button
          className="btn btn-sm"
          onClick={async () => {
            await navigator.clipboard.writeText(value);
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
          }}
        >
          <Icon.copy size={14} /> {copied ? "Copied" : label}
        </button>
      </div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div className="error-text" role="alert">
      {error}
    </div>
  );
}

export function Countdown({ seconds, onDone }: { seconds: number; onDone?: () => void }) {
  const [left, setLeft] = useState(seconds);
  useEffect(() => setLeft(seconds), [seconds]);
  useEffect(() => {
    if (left <= 0) {
      onDone?.();
      return;
    }
    const t = setTimeout(() => setLeft((v) => v - 1), 1000);
    return () => clearTimeout(t);
  }, [left, onDone]);
  const m = Math.floor(left / 60);
  const s = left % 60;
  return <span className="num">{m}:{String(s).padStart(2, "0")}</span>;
}

/** Fetch helper: keeps the previous data while refetching (no skeleton flash). */
export function useData<T>(load: () => Promise<T>, deps: unknown[]): {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    load()
      .then((d) => alive && (setData(d), setError(null)))
      .catch((e: unknown) => alive && setError(e instanceof Error ? e.message : "Could not load data"))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}
