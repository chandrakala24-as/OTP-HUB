import { useEffect, useState } from "react";
import { api, qs } from "../api";
import { Card, Drawer, Empty, ErrorNote, PageHead, StatusBadge, useData } from "../components/ui";
import { CHANNEL_LABELS, dateTime, PURPOSE_LABELS } from "../format";
import type { ClientApp, OtpRequestDetail, OtpRequestRow } from "../types";

const STATUSES = ["verified", "delivered", "sent", "pending", "expired", "failed", "locked", "cancelled"];
const EVENT_LABELS: Record<string, string> = {
  requested: "Requested",
  sent: "Sent",
  delivered: "Delivered",
  verified: "Verified",
  failed: "Failed",
  expired: "Expired",
  locked: "Locked",
};
const REASONS: Record<string, string> = {
  wrong_code: "wrong code entered",
  push_not_acknowledged: "MT Authenticator didn't confirm within 20 s",
  no_push_sent: "no push could be sent",
  channel_not_configured: "channel not configured",
  replaced: "replaced by a newer code",
  ttl: "time ran out",
};

export function Logs() {
  const apps = useData(() => api.get<ClientApp[]>("/admin/apps"), []);
  const [filters, setFilters] = useState({ app_id: "", status: "", purpose: "", channel: "", user_ref: "" });
  const [userRef, setUserRef] = useState("");
  const [items, setItems] = useState<OtpRequestRow[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  async function load(before?: string) {
    setLoading(true);
    try {
      const page = await api.get<{ items: OtpRequestRow[]; next_before: string | null }>(
        `/admin/requests${qs({ ...filters, before, limit: 50 })}`,
      );
      setItems((prev) => (before ? [...prev, ...page.items] : page.items));
      setNext(page.next_before);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load logs");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters]);

  const set = (key: keyof typeof filters) => (e: { target: { value: string } }) => setFilters({ ...filters, [key]: e.target.value });

  return (
    <>
      <PageHead title="Logs" subtitle="Every code request and what happened to it. Codes themselves are never stored or shown." />
      <div className="filters">
        <select className="select" value={filters.app_id} onChange={set("app_id")} aria-label="App">
          <option value="">All apps</option>
          {apps.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className="select" value={filters.status} onChange={set("status")} aria-label="Status">
          <option value="">Any status</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s === "cancelled" ? "replaced" : s}</option>)}
        </select>
        <select className="select" value={filters.purpose} onChange={set("purpose")} aria-label="Purpose">
          <option value="">Any purpose</option>
          {Object.entries(PURPOSE_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="select" value={filters.channel} onChange={set("channel")} aria-label="Channel">
          <option value="">Any channel</option>
          {["push", "email", "sms", "whatsapp", "app", "totp"].map((c) => <option key={c} value={c}>{CHANNEL_LABELS[c]}</option>)}
        </select>
        <form onSubmit={(e) => { e.preventDefault(); setFilters({ ...filters, user_ref: userRef.trim() }); }}>
          <input className="input" placeholder="User ref (exact)" value={userRef} onChange={(e) => setUserRef(e.target.value)} aria-label="User ref" />
        </form>
      </div>
      <ErrorNote error={error} />
      <Card>
        {!loading && items.length === 0 ? (
          <Empty>No requests match these filters.</Empty>
        ) : (
          <div className="table-wrap" style={{ opacity: loading ? 0.6 : 1 }}>
            <table className="table">
              <thead>
                <tr><th>Time</th><th>App</th><th>User</th><th>Purpose</th><th>Channel</th><th>Status</th></tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.id} className="clickable" onClick={() => setOpen(r.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setOpen(r.id)}>
                    <td style={{ whiteSpace: "nowrap" }}><span className="num">{dateTime(r.created_at)}</span></td>
                    <td>{r.app_name}</td>
                    <td className="mono">{r.user_ref}</td>
                    <td>{PURPOSE_LABELS[r.purpose]}</td>
                    <td>{r.channel_used ? CHANNEL_LABELS[r.channel_used] ?? r.channel_used : "–"}</td>
                    <td><StatusBadge status={r.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {next && (
          <div style={{ marginTop: 12 }}>
            <button className="btn" onClick={() => load(next)} disabled={loading}>Load older</button>
          </div>
        )}
      </Card>
      {open && <RequestDrawer id={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function RequestDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const { data, error } = useData(() => api.get<OtpRequestDetail>(`/admin/requests/${id}`), [id]);
  return (
    <Drawer title="Request" onClose={onClose}>
      <ErrorNote error={error} />
      {data && (
        <div className="stack">
          <dl className="kv">
            <dt>Status</dt><dd><StatusBadge status={data.status} /></dd>
            <dt>App</dt><dd>{data.app_name}</dd>
            <dt>User</dt><dd className="mono">{data.user_ref}</dd>
            <dt>Contact</dt><dd>{[data.user.email, data.user.phone].filter(Boolean).join(" · ") || "–"}</dd>
            <dt>Purpose</dt><dd>{PURPOSE_LABELS[data.purpose]}</dd>
            <dt>Channel</dt><dd>{data.channel_used ? CHANNEL_LABELS[data.channel_used] ?? data.channel_used : "–"}</dd>
            <dt>Requested</dt><dd>{dateTime(data.created_at)}</dd>
            <dt>Expires</dt><dd>{dateTime(data.expires_at)}</dd>
            <dt>Delivered</dt><dd>{dateTime(data.delivered_at)}</dd>
            <dt>Verified</dt><dd>{dateTime(data.verified_at)}</dd>
            <dt>Request id</dt><dd className="mono">{data.id}</dd>
          </dl>
          <h3>Events</h3>
          <ul className="timeline">
            {data.events.map((e, i) => {
              const reason = typeof e.detail.reason === "string" ? e.detail.reason : null;
              return (
                <li key={i}>
                  <span style={{ marginTop: 2 }}><StatusBadge status={eventStatus(e.event)} /></span>
                  <div>
                    <div className="spread">
                      <strong>{EVENT_LABELS[e.event] ?? e.event}{e.channel ? ` · ${CHANNEL_LABELS[e.channel] ?? e.channel}` : ""}</strong>
                      <span className="muted num" style={{ fontSize: 12 }}>{dateTime(e.created_at)}</span>
                    </div>
                    <div className="muted" style={{ fontSize: 12.5 }}>
                      {reason && (REASONS[reason] ?? reason)}
                      {typeof e.detail.attempt === "number" && ` (attempt ${e.detail.attempt})`}
                      {Array.isArray(e.detail.plan) && `plan: ${(e.detail.plan as string[]).map((c) => CHANNEL_LABELS[c] ?? c).join(" → ")}`}
                      {e.ip && ` · IP ${e.ip}`}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </Drawer>
  );
}

function eventStatus(event: string): string {
  return { requested: "pending", sent: "sent", delivered: "delivered", verified: "verified", failed: "failed", expired: "expired", locked: "locked" }[event] ?? event;
}
