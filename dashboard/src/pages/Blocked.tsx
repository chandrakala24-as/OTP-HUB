import { api } from "../api";
import { Card, Countdown, Empty, ErrorNote, PageHead, useData } from "../components/ui";
import { dateTime, PURPOSE_LABELS } from "../format";
import type { Admin, BlockedUser } from "../types";

export function Blocked({ admin }: { admin: Admin }) {
  const { data, error, reload } = useData(() => api.get<BlockedUser[]>("/admin/blocked"), []);

  async function unlock(b: BlockedUser) {
    if (!b.user_ref) return;
    if (!confirm(`Unlock ${b.user_ref} for ${PURPOSE_LABELS[b.purpose]} in ${b.app_name}?`)) return;
    await api.post("/admin/blocked/unlock", { app_id: b.app_id, purpose: b.purpose, user_ref: b.user_ref });
    reload();
  }

  return (
    <>
      <PageHead
        title="Blocked users"
        subtitle="Users locked for 15 minutes after too many wrong codes. The lock covers one app, one user and one purpose."
        actions={<button className="btn" onClick={reload}>Refresh</button>}
      />
      <ErrorNote error={error} />
      <Card>
        {data && data.length === 0 ? (
          <Empty>Nobody is locked out right now.</Empty>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>App</th><th>User</th><th>Purpose</th><th>Locked at</th><th>Unlocks in</th><th /></tr></thead>
              <tbody>
                {data?.map((b) => (
                  <tr key={`${b.app_id}:${b.purpose}:${b.user_ref}`}>
                    <td>{b.app_name}</td>
                    <td className="mono">{b.user_ref ?? "unknown"}</td>
                    <td>{PURPOSE_LABELS[b.purpose]}</td>
                    <td>{b.locked_at ? dateTime(new Date(b.locked_at * 1000).toISOString()) : "–"}</td>
                    <td><Countdown seconds={b.retry_after} onDone={reload} /></td>
                    <td style={{ textAlign: "right" }}>
                      {admin.role === "admin" && b.user_ref && <button className="btn btn-sm" onClick={() => unlock(b)}>Unlock now</button>}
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
