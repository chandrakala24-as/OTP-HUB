import { useEffect, useState } from "react";
import { api, describeError } from "../api";
import { Card, CopyField, Dialog, ErrorNote, PageHead, StatusBadge, useData } from "../components/ui";
import { dateTime, duration, PURPOSE_LABELS } from "../format";
import { Link } from "../router";
import type { Admin, Channel, ClientApp, HubConfig, Purpose, Rule } from "../types";
import { ChannelPicker, PurposePicker } from "./Apps";

export function AppDetail({ id, admin }: { id: string; admin: Admin }) {
  const { data: app, error, reload } = useData(() => api.get<ClientApp>(`/admin/apps/${id}`), [id]);
  const config = useData(() => api.get<HubConfig>("/admin/config"), []);
  const [newKey, setNewKey] = useState<string | null>(null);
  const [rotating, setRotating] = useState(false);
  const canEdit = admin.role === "admin";

  if (error) return <ErrorNote error={error} />;
  if (!app || !config.data) return null;

  async function toggleStatus() {
    if (!app) return;
    const next = app.status === "active" ? "suspended" : "active";
    if (next === "suspended" && !confirm(`Suspend ${app.name}? Its sends and verifications will be refused until you reactivate it.`)) return;
    await api.patch(`/admin/apps/${app.id}`, { status: next });
    reload();
  }

  return (
    <>
      <PageHead
        title={app.name}
        subtitle={<><Link to="/apps">Apps</Link> / <span className="mono">{app.slug}</span></>}
        actions={
          canEdit && !app.is_system && (
            <>
              <button className="btn" onClick={() => setRotating(true)}>Rotate API key</button>
              <button className={`btn ${app.status === "active" ? "btn-danger" : ""}`} onClick={toggleStatus}>
                {app.status === "active" ? "Suspend" : "Reactivate"}
              </button>
            </>
          )
        }
      />
      <div className="grid grid-3" style={{ alignItems: "start" }}>
        <div className="stack" style={{ gap: 16 }}>
          <SettingsCard app={app} config={config.data} canEdit={canEdit} onSaved={reload} />
          <RulesCard app={app} canEdit={canEdit} onSaved={reload} />
        </div>
        <div className="stack" style={{ gap: 16 }}>
          <Card title="Key and status">
            <dl className="kv">
              <dt>Status</dt><dd><StatusBadge status={app.status} /></dd>
              <dt>API key</dt><dd className="mono">{app.api_key_prefix}…</dd>
              {app.previous_key_expires_at && (<><dt>Old key works until</dt><dd>{dateTime(app.previous_key_expires_at)}</dd></>)}
              <dt>Registered</dt><dd>{dateTime(app.created_at)}</dd>
            </dl>
          </Card>
          <Card title="Integration">
            <p className="muted" style={{ marginTop: 0, fontSize: 13 }}>
              Send a code, then check what the user typed. Use the Python or npm SDK, or call the API directly:
            </p>
            <pre className="snippet" tabIndex={0} aria-label="Example API calls">{`POST ${config.data.public_base_url}/v1/otp/send
X-API-Key: ${app.api_key_prefix}_…
{"user_ref": "emp-1042", "destination": "a@b.com", "purpose": "login"}

POST ${config.data.public_base_url}/v1/otp/verify
X-API-Key: ${app.api_key_prefix}_…
{"request_id": "<from send>", "code": "123456"}`}</pre>
          </Card>
        </div>
      </div>

      {rotating && (
        <RotateDialog
          app={app}
          onClose={() => setRotating(false)}
          onRotated={(key) => { setRotating(false); setNewKey(key); reload(); }}
        />
      )}
      {newKey && (
        <Dialog title="New API key" onClose={() => setNewKey(null)}>
          <div className="stack">
            <p style={{ margin: 0 }}>Shown <strong>only once</strong>. Update the app's secrets before the old key stops working.</p>
            <CopyField value={newKey} label="Copy API key" />
          </div>
        </Dialog>
      )}
    </>
  );
}

function SettingsCard({ app, config, canEdit, onSaved }: { app: ClientApp; config: HubConfig; canEdit: boolean; onSaved: () => void }) {
  const [channels, setChannels] = useState<Channel[]>(app.allowed_channels);
  const [purposes, setPurposes] = useState<Purpose[]>(app.allowed_purposes);
  const [totp, setTotp] = useState(app.totp_enabled);
  const [limit, setLimit] = useState(app.rate_limit_per_hour);
  const [name, setName] = useState(app.name);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    setChannels(app.allowed_channels);
    setPurposes(app.allowed_purposes);
    setTotp(app.totp_enabled);
    setLimit(app.rate_limit_per_hour);
    setName(app.name);
  }, [app]);

  async function save() {
    setError(null);
    try {
      await api.patch(`/admin/apps/${app.id}`, {
        name, allowed_channels: channels, allowed_purposes: purposes, totp_enabled: totp, rate_limit_per_hour: limit,
      });
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
      onSaved();
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <Card title="Settings" subtitle="What this app's API key is allowed to do.">
      <div className="stack">
        <div className="field">
          <label htmlFor="name">Name</label>
          <input id="name" className="input" value={name} disabled={!canEdit} onChange={(e) => setName(e.target.value)} />
        </div>
        <ChannelPicker config={config} value={channels} onChange={setChannels} disabled={!canEdit} />
        <PurposePicker value={purposes} onChange={setPurposes} disabled={!canEdit} />
        <label className="chip-toggle" style={{ alignSelf: "flex-start" }}>
          <input type="checkbox" checked={totp} disabled={!canEdit} onChange={(e) => setTotp(e.target.checked)} />
          Offline codes (TOTP) from the MT Authenticator
        </label>
        <div className="field" style={{ maxWidth: 240 }}>
          <label htmlFor="limit">Max sends per hour (whole app)</label>
          <input id="limit" className="input" type="number" min={1} value={limit} disabled={!canEdit} onChange={(e) => setLimit(Number(e.target.value))} />
        </div>
        <ErrorNote error={error} />
        {canEdit && (
          <div className="row">
            <button className="btn btn-primary" onClick={save} disabled={!channels.length || !purposes.length}>Save settings</button>
            {saved && <span className="muted">Saved</span>}
          </div>
        )}
      </div>
    </Card>
  );
}

const RULE_FIELDS: { key: keyof Rule; label: string; hint: (d: number) => string }[] = [
  { key: "ttl_seconds", label: "Expiry (s)", hint: (d) => `at most ${d}` },
  { key: "max_attempts", label: "Max wrong attempts", hint: (d) => `at most ${d}` },
  { key: "resend_wait_seconds", label: "Resend wait (s)", hint: (d) => `at least ${d}` },
  { key: "max_per_hour", label: "Max sends per hour", hint: (d) => `at most ${d}` },
];

function RulesCard({ app, canEdit, onSaved }: { app: ClientApp; canEdit: boolean; onSaved: () => void }) {
  const [editing, setEditing] = useState<Purpose | null>(null);
  const [draft, setDraft] = useState<Rule | null>(null);
  const [error, setError] = useState<string | null>(null);
  const purposes = (Object.keys(app.rules) as Purpose[]).filter((p) => app.allowed_purposes.includes(p));

  async function save(purpose: Purpose) {
    setError(null);
    try {
      await api.put(`/admin/apps/${app.id}/rules/${purpose}`, draft);
      setEditing(null);
      onSaved();
    } catch (err) {
      setError(describeError(err));
    }
  }
  async function reset(purpose: Purpose) {
    await api.del(`/admin/apps/${app.id}/rules/${purpose}`);
    onSaved();
  }

  return (
    <Card title="Validity rules" subtitle="Every code is 6 digits and works once. Apps may tighten the hub defaults, never loosen them.">
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr><th>Purpose</th>{RULE_FIELDS.map((f) => <th key={f.key} className="num">{f.label}</th>)}<th /></tr>
          </thead>
          <tbody>
            {purposes.map((p) => {
              const r = app.rules[p];
              const isEditing = editing === p && draft;
              return (
                <tr key={p}>
                  <td>
                    {PURPOSE_LABELS[p]}
                    <div className="muted" style={{ fontSize: 12 }}>{r.custom ? "tightened" : "hub default"} · expires in {duration(r.effective.ttl_seconds)}</div>
                  </td>
                  {RULE_FIELDS.map((f) => (
                    <td key={f.key} className="num">
                      {isEditing ? (
                        <input
                          className="input num"
                          style={{ width: 84, textAlign: "right" }}
                          type="number"
                          aria-label={`${PURPOSE_LABELS[p]} ${f.label}, ${f.hint(r.default[f.key])}`}
                          title={f.hint(r.default[f.key])}
                          value={draft[f.key]}
                          onChange={(e) => setDraft({ ...draft, [f.key]: Number(e.target.value) })}
                        />
                      ) : (
                        <>
                          {r.effective[f.key]}
                          {r.effective[f.key] !== r.default[f.key] && <div className="muted" style={{ fontSize: 11.5 }}>default {r.default[f.key]}</div>}
                        </>
                      )}
                    </td>
                  ))}
                  <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                    {canEdit && (isEditing ? (
                      <>
                        <button className="btn btn-primary btn-sm" onClick={() => save(p)}>Save</button>{" "}
                        <button className="btn btn-sm" onClick={() => { setEditing(null); setError(null); }}>Cancel</button>
                      </>
                    ) : (
                      <>
                        <button className="btn btn-sm" onClick={() => { setEditing(p); setDraft({ ...r.effective }); setError(null); }}>Tighten</button>
                        {r.custom && <>{" "}<button className="btn btn-sm btn-ghost" onClick={() => reset(p)}>Reset</button></>}
                      </>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <ErrorNote error={error} />
      <p className="muted" style={{ fontSize: 12.5, marginBottom: 0 }}>
        Too many wrong attempts deletes the code and locks that user and purpose for 15 minutes. A new code cancels the old one.
      </p>
    </Card>
  );
}

function RotateDialog({ app, onClose, onRotated }: { app: ClientApp; onClose: () => void; onRotated: (key: string) => void }) {
  const [grace, setGrace] = useState(60);
  const [error, setError] = useState<string | null>(null);
  async function rotate() {
    try {
      const res = await api.post<{ api_key: string }>(`/admin/apps/${app.id}/rotate-key`, { grace_minutes: grace });
      onRotated(res.api_key);
    } catch (err) {
      setError(describeError(err));
    }
  }
  return (
    <Dialog title={`Rotate the API key for ${app.name}`} onClose={onClose}>
      <div className="stack">
        <p style={{ margin: 0 }}>A new key is created. How long should the current key keep working?</p>
        <select className="select" value={grace} onChange={(e) => setGrace(Number(e.target.value))} aria-label="Grace period">
          <option value={0}>Stop it now (key leaked)</option>
          <option value={60}>1 hour</option>
          <option value={24 * 60}>24 hours</option>
          <option value={7 * 24 * 60}>7 days</option>
        </select>
        <ErrorNote error={error} />
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" onClick={rotate}>Create new key</button>
        </div>
      </div>
    </Dialog>
  );
}
