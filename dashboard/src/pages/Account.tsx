import QRCode from "qrcode";
import { useEffect, useState } from "react";
import { api, describeError } from "../api";
import { Icon } from "../components/icons";
import { Card, Countdown, CopyField, ErrorNote, PageHead, useData } from "../components/ui";
import { relative } from "../format";
import type { Admin, DeviceRow, Enrollment } from "../types";

/** Link the admin's own MT Authenticator so dashboard 2FA arrives by push and works offline. */
export function Account({ admin }: { admin: Admin }) {
  const devices = useData(() => api.get<DeviceRow[]>("/admin/me/devices"), []);
  const [enrollment, setEnrollment] = useState<Enrollment | null>(null);
  const [baseline, setBaseline] = useState(0);
  const [linked, setLinked] = useState(false);
  const [qr, setQr] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const phones = devices.data ?? [];

  useEffect(() => {
    if (!enrollment) return setQr(null);
    QRCode.toDataURL(enrollment.enrollment_uri, { margin: 1, width: 220, errorCorrectionLevel: "M" }).then(setQr);
  }, [enrollment]);

  // While the QR is on screen, watch for the phone to finish linking.
  const { reload } = devices;
  useEffect(() => {
    if (!enrollment) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enrollment]);
  useEffect(() => {
    if (enrollment && phones.length > baseline) {
      setEnrollment(null);
      setLinked(true);
    }
  }, [enrollment, phones.length, baseline]);

  async function start() {
    setError(null);
    setLinked(false);
    try {
      setBaseline(phones.length);
      setEnrollment(await api.post<Enrollment>("/admin/me/device-enrollment"));
    } catch (err) {
      setError(describeError(err));
    }
  }

  async function remove(d: DeviceRow) {
    if (!confirm("Remove this phone? Sign-in codes will come by email until you link a phone again.")) return;
    try {
      await api.del(`/admin/me/devices/${d.id}`);
      setLinked(false);
      reload();
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <>
      <PageHead title="Your account" subtitle={`${admin.name} · ${admin.email} · ${admin.role === "admin" ? "Administrator" : "Viewer"}`} />
      <div className="grid grid-2" style={{ alignItems: "start" }}>
        <Card title="MT Authenticator" subtitle="Get sign-in codes as a push on your phone, plus offline codes that work without internet.">
          <div className="stack">
            {phones.length === 0 && !enrollment && <p className="muted" style={{ margin: 0 }}>No phone linked. Sign-in codes come by email.</p>}
            {linked && (
              <div className="notice" role="status">
                <Icon.check size={16} style={{ color: "var(--good)" }} /> Phone linked. Your next sign-in code will arrive as a push.
              </div>
            )}
            {phones.map((d) => (
              <div key={d.id} className="spread notice">
                <div>
                  <strong>{d.name ?? "Phone"}</strong>
                  <div className="muted" style={{ fontSize: 12.5 }}>
                    {d.platform === "ios" ? "iOS" : "Android"} · linked {relative(d.created_at)} · seen {relative(d.last_seen_at)}
                    {d.totp ? " · offline codes on" : ""}
                  </div>
                </div>
                <button className="btn btn-sm btn-danger" onClick={() => remove(d)}>Remove</button>
              </div>
            ))}
            {enrollment ? (
              <div className="stack" style={{ alignItems: "flex-start" }}>
                <p style={{ margin: 0 }}>
                  Open the MT Authenticator, tap <strong>Add account</strong> and scan this code. It expires in{" "}
                  <Countdown seconds={enrollment.expires_in} onDone={() => setEnrollment(null)} />.
                </p>
                {qr && <img src={qr} width={220} height={220} alt="QR code for linking the MT Authenticator" style={{ borderRadius: 8, background: "#fff" }} />}
                <details>
                  <summary className="muted" style={{ cursor: "pointer" }}>Can't scan? Copy the link instead</summary>
                  <div style={{ marginTop: 8 }}><CopyField value={enrollment.enrollment_uri} label="Copy link" /></div>
                </details>
                <p className="muted" style={{ margin: 0, fontSize: 12.5 }}>This page updates by itself once the phone is linked.</p>
                <button className="btn" onClick={() => setEnrollment(null)}>Cancel</button>
              </div>
            ) : (
              <div><button className="btn btn-primary" onClick={start}>{phones.length ? "Link another phone" : "Link a phone"}</button></div>
            )}
            <ErrorNote error={error ?? devices.error} />
          </div>
        </Card>
        <Card title="How sign-in works">
          <ol style={{ margin: 0, paddingLeft: 18 }} className="stack">
            <li>Enter your company email and password.</li>
            <li>The hub sends a 6-digit code: by push to your MT Authenticator if linked, otherwise by email. If the push isn't confirmed within 20 seconds, it is emailed too.</li>
            <li>No signal? Use the offline code shown in the MT Authenticator.</li>
          </ol>
        </Card>
      </div>
    </>
  );
}
