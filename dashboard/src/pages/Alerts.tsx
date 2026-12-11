import { useState } from "react";
import { api, qs } from "../api";
import { Icon } from "../components/icons";
import { Card, Empty, ErrorNote, PageHead, useData } from "../components/ui";
import { dateTime } from "../format";
import type { AlertRow } from "../types";

const KIND: Record<string, { label: string; color: string }> = {
  send_spike: { label: "Unusual number of sends", color: "var(--serious)" },
  failure_spike: { label: "Unusual delivery or code failures", color: "var(--critical)" },
  lockout_spike: { label: "Unusual number of lockouts", color: "var(--serious)" },
};

export function Alerts() {
  const [all, setAll] = useState(false);
  const { data, error, reload } = useData(() => api.get<AlertRow[]>(`/admin/alerts${qs({ include_acknowledged: all })}`), [all]);

  async function ack(id: number) {
    await api.post(`/admin/alerts/${id}/ack`);
    reload();
  }

  return (
    <>
      <PageHead
        title="Alerts"
        subtitle="Raised when sends, failures or lockouts spike against the last 24 hours. Also sent by email or webhook if configured."
        actions={
          <label className="chip-toggle">
            <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show acknowledged
          </label>
        }
      />
      <ErrorNote error={error} />
      <Card>
        {data && data.length === 0 ? (
          <Empty>No {all ? "" : "open "}alerts. Traffic looks normal.</Empty>
        ) : (
          <ul className="timeline">
            {data?.map((a) => {
              const kind = KIND[a.kind] ?? { label: a.kind, color: "var(--serious)" };
              return (
                <li key={a.id}>
                  <Icon.warning size={16} style={{ color: kind.color, marginTop: 2 }} />
                  <div className="spread" style={{ alignItems: "flex-start" }}>
                    <div>
                      <strong>{kind.label}</strong>
                      <div>{a.message}</div>
                      <div className="muted" style={{ fontSize: 12.5 }}>
                        {dateTime(a.created_at)}
                        {a.acknowledged_at && ` · acknowledged by ${a.acknowledged_by} ${dateTime(a.acknowledged_at)}`}
                      </div>
                    </div>
                    {!a.acknowledged_at && <button className="btn btn-sm" onClick={() => ack(a.id)}>Acknowledge</button>}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </>
  );
}
