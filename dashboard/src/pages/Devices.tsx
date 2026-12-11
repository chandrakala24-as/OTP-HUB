import { useState } from "react";
import { api, describeError, qs } from "../api";
import { Card, Empty, ErrorNote, PageHead, StatusBadge, useData } from "../components/ui";
import { relative, shortDate } from "../format";
import type { Admin, ClientApp, DeviceRow } from "../types";

export function Devices({ admin }: { admin: Admin }) {
  const apps = useData(() => api.get<ClientApp[]>("/admin/apps"), []);
  const [appId, setAppId] = useState("");
  const [status, setStatus] = useState("active");
  const [userRef, setUserRef] = useState("");
  const [query, setQuery] = useState("");
  const { data, error, reload } = useData(
    () => api.get<DeviceRow[]>(`/admin/devices${qs({ app_id: appId, status, user_ref: query })}`),
    [appId, status, query],
  );
  const [actionError, setActionError] = useState<string | null>(null);

  async function remove(d: DeviceRow) {
    if (!confirm(`Remove ${d.name ?? "this phone"} for ${d.user_ref}? Codes will go by email or SMS until they link a phone again.`)) return;
    try {
      await api.del(`/admin/devices/${d.id}`);
      reload();
    } catch (err) {
      setActionError(describeError(err));
    }
  }

  return (
    <>
      <PageHead title="MT Authenticator devices" subtitle="Phones linked to a user of a company app. Remove a lost or old phone here." />
      <div className="filters">
        <select className="select" value={appId} onChange={(e) => setAppId(e.target.value)} aria-label="App">
          <option value="">All apps</option>
          {apps.data?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className="select" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="active">Active</option>
          <option value="revoked">Removed</option>
          <option value="">Any</option>
        </select>
        <form onSubmit={(e) => { e.preventDefault(); setQuery(userRef.trim()); }}>
          <input className="input" placeholder="User ref (exact)" value={userRef} onChange={(e) => setUserRef(e.target.value)} aria-label="User ref" />
        </form>
      </div>
      <ErrorNote error={error ?? actionError} />
      <Card>
        {data && data.length === 0 ? (
          <Empty>No devices match.</Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>App</th><th>User</th><th>Phone</th><th>Push</th><th>Offline codes</th><th>Last seen</th><th>Linked</th><th>Status</th><th /></tr></thead>
              <tbody>
                {data?.map((d) => (
                  <tr key={d.id}>
                    <td>{d.app_name}</td>
                    <td className="mono">{d.user_ref}</td>
                    <td>{d.name ?? "Unnamed"} <span className="muted">· {d.platform === "ios" ? "iOS" : "Android"}</span></td>
                    <td>{d.has_push_token ? d.push_provider.toUpperCase() : <span className="muted">no token (polls)</span>}</td>
                    <td>{d.totp ? "Yes" : "No"}</td>
                    <td>{relative(d.last_seen_at)}</td>
                    <td>{shortDate(d.created_at)}</td>
                    <td><StatusBadge status={d.status} /></td>
                    <td style={{ textAlign: "right" }}>
                      {admin.role === "admin" && d.status === "active" && <button className="btn btn-sm btn-danger" onClick={() => remove(d)}>Remove</button>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
