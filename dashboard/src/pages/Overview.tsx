import { useState } from "react";
import { api, qs } from "../api";
import { BarList, MeterList, SegmentedBar, StatTile, type Part } from "../components/charts/Bars";
import { ChartCard, Legend } from "../components/charts/ChartCard";
import { LineChart, Sparkline } from "../components/charts/LineChart";
import { Icon } from "../components/icons";
import { Empty, ErrorNote, PageHead, useData } from "../components/ui";
import { bucketLabel, CHANNEL_LABELS, count, fullCount, percent } from "../format";
import { Link } from "../router";
import type { ClientApp, Stats } from "../types";

const RANGES = [
  { hours: 24, label: "Last 24 hours", short: "24 h" },
  { hours: 24 * 7, label: "Last 7 days", short: "7 days" },
  { hours: 24 * 30, label: "Last 30 days", short: "30 days" },
  { hours: 24 * 90, label: "Last 90 days", short: "90 days" },
];

type Delta = { text: string; tone: "good" | "bad" | "neutral"; direction: "up" | "down" | "flat" } | null;

function countDelta(cur: number, prev: number): Delta {
  if (!prev) return cur ? { text: "new this period", tone: "neutral", direction: "flat" } : null;
  const change = (cur - prev) / prev;
  const direction = Math.abs(change) < 0.005 ? "flat" : change > 0 ? "up" : "down";
  return { text: `${Math.abs(change * 100).toFixed(0)}% vs previous`, tone: "neutral", direction };
}

function rateDelta(cur: number | null, prev: number | null, upIsGood: boolean): Delta {
  if (cur === null || prev === null) return null;
  const pts = (cur - prev) * 100;
  if (Math.abs(pts) < 0.5) return { text: "no change", tone: "neutral", direction: "flat" };
  const up = pts > 0;
  return { text: `${Math.abs(pts).toFixed(1)} pts vs previous`, tone: up === upIsGood ? "good" : "bad", direction: up ? "up" : "down" };
}

export function Overview() {
  const [hours, setHours] = useState(24);
  const [appId, setAppId] = useState("");
  const apps = useData(() => api.get<ClientApp[]>("/admin/apps"), []);
  const { data, error, loading } = useData(() => api.get<Stats>(`/admin/stats${qs({ hours, app_id: appId, tz_offset: -new Date().getTimezoneOffset() })}`), [hours, appId]);
  const range = RANGES.find((r) => r.hours === hours)!;

  return (
    <>
      <PageHead title="Overview" subtitle="Traffic, delivery and verification across every company app." />

      {/* One filter row, above everything it scopes */}
      <div className="filters">
        <div className="segmented" role="group" aria-label="Time range">
          {RANGES.map((r) => (
            <button key={r.hours} aria-pressed={hours === r.hours} onClick={() => setHours(r.hours)} title={r.label}>
              {hours === r.hours && <Icon.check size={14} />}
              {r.short}
            </button>
          ))}
        </div>
        <select className="select" value={appId} onChange={(e) => setAppId(e.target.value)} aria-label="App">
          <option value="">All apps</option>
          {apps.data?.map((a) => (
            <option key={a.id} value={a.id}>{a.name}</option>
          ))}
        </select>
        {data && <span className="muted" style={{ fontSize: 12.5 }}>Updated {new Date(data.generated_at).toLocaleTimeString("en-GB")}</span>}
      </div>

      <ErrorNote error={error} />
      {data && data.open_alerts > 0 && (
        <div className="notice row" style={{ marginBottom: 16 }}>
          <Icon.warning size={16} style={{ color: "var(--serious)" }} />
          <span>
            {data.open_alerts} open alert{data.open_alerts === 1 ? "" : "s"} about unusual traffic.
          </span>
          <Link to="/alerts">Review alerts</Link>
        </div>
      )}
      {data && <Dashboard stats={data} rangeLabel={range.label.toLowerCase()} loading={loading} />}
    </>
  );
}

function Dashboard({ stats, rangeLabel, loading }: { stats: Stats; rangeLabel: string; loading: boolean }) {
  const t = stats.totals;
  const waiting = t.pending + t.sent + t.delivered;
  const x = stats.timeseries.map((p) => p.bucket);

  const outcomeParts: Part[] = [
    { key: "verified", label: "Verified", value: t.verified, color: "var(--good)", ink: "#ffffff", icon: "check", iconColor: "var(--good)" },
    { key: "waiting", label: "Not used yet", value: waiting, color: "var(--neutral-fill)", ink: "var(--neutral-ink)", icon: "dots", iconColor: "var(--ink-2)" },
    { key: "expired", label: "Expired unused", value: t.expired, color: "var(--warning)", ink: "#0b0b0b", icon: "clock", iconColor: "var(--warning)" },
    { key: "locked", label: "Locked out", value: t.locked, color: "var(--serious)", ink: "#ffffff", icon: "lock", iconColor: "var(--serious)" },
    { key: "failed", label: "Delivery failed", value: t.failed, color: "var(--critical)", ink: "#ffffff", icon: "x", iconColor: "var(--critical)" },
  ];
  const channels = [...stats.by_channel].sort((a, b) => b.requests - a.requests);
  const appsByVolume = [...stats.by_app].sort((a, b) => b.requests - a.requests);

  return (
    <div className={`stack ${loading ? "loading" : ""}`} style={{ gap: 16 }}>
      <div className="kpis">
        <StatTile
          label="Codes requested"
          value={count(t.requested)}
          delta={countDelta(t.requested, stats.previous.requested)}
          trend={<Sparkline values={stats.timeseries.filter((p) => !p.partial).map((p) => p.requested)} label="Codes requested, recent trend" />}
        />
        <StatTile
          label="Success rate"
          value={percent(stats.rates.success)}
          delta={rateDelta(stats.rates.success, stats.previous.success, true)}
          foot={`${fullCount(t.verified)} verified`}
        />
        <StatTile
          label="Push answered"
          value={percent(stats.rates.push_ack)}
          foot={stats.push.planned ? `${fullCount(stats.push.fell_back)} fell back` : "no push sends"}
        />
        <StatTile
          label="Delivery failures"
          value={percent(stats.rates.delivery_failure, 1)}
          delta={rateDelta(stats.rates.delivery_failure, stats.previous.delivery_failure, false)}
          foot={`${fullCount(t.failed)} codes`}
        />
        <StatTile
          label="Blocked right now"
          value={fullCount(stats.blocked_now)}
          foot={<Link to="/blocked">View</Link>}
          delta={
            stats.blocked_now
              ? { text: "locked for 15 min", tone: "neutral", direction: "flat" }
              : { text: "nobody locked", tone: "neutral", direction: "flat" }
          }
        />
      </div>

      {t.requested === 0 ? (
        <div className="card">
          <Empty>No codes were requested in the {rangeLabel}.</Empty>
        </div>
      ) : (
        <>
          <ChartCard
            title="Traffic"
            subtitle={`Codes requested and verified per ${stats.bucket}, ${rangeLabel}`}
            legend={<Legend items={[{ label: "Requested", color: "var(--series-1)" }, { label: "Verified", color: "var(--series-2)" }]} />}
            table={
              <table className="table">
                <thead>
                  <tr><th>{stats.bucket === "hour" ? "Hour" : "Day"}</th><th className="num">Requested</th><th className="num">Verified</th><th className="num">Failed or locked</th></tr>
                </thead>
                <tbody>
                  {stats.timeseries.map((p) => (
                    <tr key={p.bucket}>
                      <td>{bucketLabel(p.bucket, stats.bucket)}{p.partial && <span className="muted"> (so far)</span>}</td>
                      <td className="num">{fullCount(p.requested)}</td>
                      <td className="num">{fullCount(p.verified)}</td>
                      <td className="num">{fullCount(p.failed)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            }
          >
            <LineChart
              ariaLabel="Codes requested and verified over time"
              x={x}
              unit={stats.bucket}
              partialLast={stats.timeseries[stats.timeseries.length - 1]?.partial ?? false}
              series={[
                { key: "requested", label: "Requested", color: "var(--series-1)", values: stats.timeseries.map((p) => p.requested) },
                { key: "verified", label: "Verified", color: "var(--series-2)", values: stats.timeseries.map((p) => p.verified) },
              ]}
            />
          </ChartCard>

          <ChartCard
            title="How codes ended"
            subtitle={`${fullCount(t.requested - t.cancelled)} codes, ${rangeLabel}. Codes replaced by a newer one (${fullCount(t.cancelled)}) are left out.`}
            table={
              <table className="table">
                <thead><tr><th>Outcome</th><th className="num">Codes</th><th className="num">Share</th></tr></thead>
                <tbody>
                  {outcomeParts.map((p) => (
                    <tr key={p.key}>
                      <td>{p.label}</td>
                      <td className="num">{fullCount(p.value)}</td>
                      <td className="num">{percent(p.value / Math.max(t.requested - t.cancelled, 1))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            }
          >
            <SegmentedBar parts={outcomeParts} ariaLabel="How codes ended" />
          </ChartCard>

          <div className="grid grid-2">
            <ChartCard
              title="Codes by channel"
              subtitle="Where each code was finally delivered"
              table={
                <table className="table">
                  <thead><tr><th>Channel</th><th className="num">Codes</th><th className="num">Verified</th><th className="num">Success rate</th></tr></thead>
                  <tbody>
                    {channels.map((c) => (
                      <tr key={c.channel}>
                        <td>{CHANNEL_LABELS[c.channel] ?? c.channel}</td>
                        <td className="num">{fullCount(c.requests)}</td>
                        <td className="num">{fullCount(c.verified)}</td>
                        <td className="num">{percent(c.success_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              }
            >
              <BarList
                ariaLabel="Codes by channel"
                rows={channels.map((c) => ({
                  key: c.channel,
                  label: CHANNEL_LABELS[c.channel] ?? c.channel,
                  value: c.requests,
                  tooltip: [
                    { label: "codes", value: fullCount(c.requests) },
                    { label: "verified", value: fullCount(c.verified) },
                    { label: "success rate", value: percent(c.success_rate) },
                  ],
                }))}
              />
              {stats.push.planned > 0 && (
                <p className="muted" style={{ fontSize: 12.5, margin: "12px 0 0" }}>
                  {fullCount(stats.push.planned)} codes went to the MT Authenticator first; {fullCount(stats.push.acknowledged)} were
                  acknowledged and {fullCount(stats.push.fell_back)} fell back to email, SMS or WhatsApp.
                </p>
              )}
            </ChartCard>

            <ChartCard
              title="Success rate by app"
              subtitle="Share of codes that were verified"
              table={
                <table className="table">
                  <thead><tr><th>App</th><th className="num">Codes</th><th className="num">Verified</th><th className="num">Success rate</th></tr></thead>
                  <tbody>
                    {appsByVolume.map((a) => (
                      <tr key={a.app_id}>
                        <td>{a.name}</td>
                        <td className="num">{fullCount(a.requests)}</td>
                        <td className="num">{fullCount(a.verified)}</td>
                        <td className="num">{percent(a.success_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              }
            >
              <MeterList
                ariaLabel="Success rate by app"
                rows={appsByVolume.map((a) => ({
                  key: a.app_id,
                  name: a.name,
                  sub: `${fullCount(a.requests)} codes`,
                  ratio: a.success_rate,
                }))}
              />
            </ChartCard>
          </div>
        </>
      )}
    </div>
  );
}
