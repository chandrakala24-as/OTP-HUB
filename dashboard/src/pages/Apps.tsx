import { useState, type FormEvent } from "react";
import { api, describeError } from "../api";
import { Card, CopyField, Dialog, Empty, ErrorNote, PageHead, StatusBadge, useData } from "../components/ui";
import { CHANNEL_LABELS, PURPOSE_LABELS, shortDate } from "../format";
import { Link, useRouter } from "../router";
import type { Admin, Channel, ClientApp, HubConfig, Purpose } from "../types";

const ALL_CHANNELS: Channel[] = ["push", "email", "sms", "whatsapp", "app"];
const ALL_PURPOSES: Purpose[] = ["login", "signup", "password_reset", "payment", "gate_pass"];

export function Apps({ admin }: { admin: Admin }) {
  const { data, error, reload } = useData(() => api.get<ClientApp[]>("/admin/apps"), []);
  const config = useData(() => api.get<HubConfig>("/admin/config"), []);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<{ app: ClientApp; api_key: string } | null>(null);
  const { navigate } = useRouter();
  const apps = data?.filter((a) => !a.is_system) ?? [];
  const system = data?.find((a) => a.is_system);

  return (
    <>
      <PageHead
        title="Apps and API keys"
        subtitle="The company apps allowed to use the hub, with their channels, purposes and rules."
        actions={admin.role === "admin" && <button className="btn btn-primary" onClick={() => setCreating(true)}>Register an app</button>}
      />
      <ErrorNote error={error} />
      <Card>
        {data && apps.length === 0 ? (
          <Empty>No apps yet. Register the ERP first, then GenPrep and the Question Bank Portal.</Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr><th>App</th><th>Status</th><th>Channels</th><th>Purposes</th><th>API key</th><th className="num">Sends / hour</th><th>Created</th></tr>
              </thead>
              <tbody>
                {apps.map((a) => (
                  <tr key={a.id} className="clickable" onClick={() => navigate(`/apps/${a.id}`)}>
                    <td>
                      <Link to={`/apps/${a.id}`}>{a.name}</Link>
                      <div className="muted mono">{a.slug}</div>
                    </td>
                    <td><StatusBadge status={a.status} /></td>
                    <td><div className="row" style={{ gap: 4 }}>{a.allowed_channels.map((c) => <span key={c} className="chip">{CHANNEL_LABELS[c]}</span>)}{a.totp_enabled && <span className="chip">Offline codes</span>}</div></td>
                    <td className="muted">{a.allowed_purposes.length === ALL_PURPOSES.length ? "All" : a.allowed_purposes.map((p) => PURPOSE_LABELS[p]).join(", ")}</td>
                    <td className="mono">{a.api_key_prefix}…</td>
                    <td className="num">{a.rate_limit_per_hour.toLocaleString("en-GB")}</td>
                    <td className="muted">{shortDate(a.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {system && (
          <p className="muted" style={{ fontSize: 12.5, margin: "14px 0 0" }}>
            The dashboard's own sign-in codes go through the hub as the system app "{system.name}" (no API key).
          </p>
        )}
      </Card>

      {creating && config.data && (
        <CreateAppDialog
          config={config.data}
          onClose={() => setCreating(false)}
          onCreated={(result) => {
            setCreating(false);
            setCreated(result);
            reload();
          }}
        />
      )}
      {created && (
        <Dialog title="App registered" onClose={() => setCreated(null)}>
          <div className="stack">
            <p style={{ margin: 0 }}>
              This is the API key for <strong>{created.app.name}</strong>. It is shown <strong>only once</strong>: the hub stores
              just a hash of it. Put it in the app's secrets as <code>X-API-Key</code>.
            </p>
            <CopyField value={created.api_key} label="Copy API key" />
            <div className="row">
              <button className="btn btn-primary" onClick={() => { const id = created.app.id; setCreated(null); navigate(`/apps/${id}`); }}>
                Open app settings
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}

function slugify(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 50);
}

function CreateAppDialog({ config, onClose, onCreated }: {
  config: HubConfig;
  onClose: () => void;
  onCreated: (r: { app: ClientApp; api_key: string }) => void;
}) {
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugTouched, setSlugTouched] = useState(false);
  const [channels, setChannels] = useState<Channel[]>(["push", "email"]);
  const [purposes, setPurposes] = useState<Purpose[]>([...ALL_PURPOSES]);
  const [totp, setTotp] = useState(false);
  const [limit, setLimit] = useState(1000);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onCreated(await api.post("/admin/apps", {
        name, slug, allowed_channels: channels, allowed_purposes: purposes, totp_enabled: totp, rate_limit_per_hour: limit,
      }));
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title="Register an app" onClose={onClose}>
      <form className="stack" onSubmit={submit}>
        <div className="field">
          <label htmlFor="app-name">Name</label>
          <input id="app-name" className="input" required minLength={2} maxLength={100} value={name}
            onChange={(e) => { setName(e.target.value); if (!slugTouched) setSlug(slugify(e.target.value)); }} />
        </div>
        <div className="field">
          <label htmlFor="app-slug">Slug</label>
          <input id="app-slug" className="input mono" required pattern="[a-z0-9][a-z0-9-]{1,48}[a-z0-9]" value={slug}
            onChange={(e) => { setSlug(e.target.value); setSlugTouched(true); }} />
          <span className="hint">Lowercase letters, digits and dashes. Used in logs.</span>
        </div>
        <ChannelPicker config={config} value={channels} onChange={setChannels} />
        <PurposePicker value={purposes} onChange={setPurposes} />
        <label className="chip-toggle" style={{ alignSelf: "flex-start" }}>
          <input type="checkbox" checked={totp} onChange={(e) => setTotp(e.target.checked)} />
          Allow offline codes (TOTP) from the MT Authenticator, for staff and admin logins
        </label>
        <div className="field">
          <label htmlFor="app-limit">Max sends per hour for the whole app</label>
          <input id="app-limit" className="input" type="number" min={1} max={1000000} value={limit} onChange={(e) => setLimit(Number(e.target.value))} />
        </div>
        <ErrorNote error={error} />
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn btn-primary" disabled={busy || !channels.length || !purposes.length}>Register and create key</button>
        </div>
      </form>
    </Dialog>
  );
}

export function ChannelPicker({ config, value, onChange, disabled = false }: {
  config: HubConfig;
  value: Channel[];
  onChange: (v: Channel[]) => void;
  disabled?: boolean;
}) {
  return (
    <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
      <legend className="label" style={{ marginBottom: 6 }}>Channels</legend>
      <div className="check-row">
        {ALL_CHANNELS.map((c) => (
          <label key={c} className="chip-toggle" title={config.channels[c] ? "" : "Not configured on this hub yet"}>
            <input
              type="checkbox"
              disabled={disabled}
              checked={value.includes(c)}
              onChange={(e) => onChange(e.target.checked ? [...value, c] : value.filter((x) => x !== c))}
            />
            {CHANNEL_LABELS[c]}
            {!config.channels[c] && <span className="muted" style={{ fontSize: 12 }}>(not configured)</span>}
          </label>
        ))}
      </div>
      <span className="hint">
        Push to the MT Authenticator is tried first; email, SMS and WhatsApp are fallbacks. App inbox is used only when your
        app asks for it: the code is shown in your app's own OTP section (GET /v1/otp/inbox).
      </span>
    </fieldset>
  );
}

export function PurposePicker({ value, onChange, disabled = false }: { value: Purpose[]; onChange: (v: Purpose[]) => void; disabled?: boolean }) {
  return (
    <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
      <legend className="label" style={{ marginBottom: 6 }}>Purposes</legend>
      <div className="check-row">
        {ALL_PURPOSES.map((p) => (
          <label key={p} className="chip-toggle">
            <input
              type="checkbox"
              disabled={disabled}
              checked={value.includes(p)}
              onChange={(e) => onChange(e.target.checked ? [...value, p] : value.filter((x) => x !== p))}
            />
            {PURPOSE_LABELS[p]}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
