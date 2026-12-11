import { useState, type FormEvent } from "react";
import { api, ApiError, describeError } from "../api";
import { Icon } from "../components/icons";
import { Countdown, ErrorNote } from "../components/ui";
import type { Admin, LoginChallenge, VerifyResult } from "../types";

/** Company login, then a second factor sent by the hub itself (push to MT Authenticator, else email). */
export function Login({ onSignedIn }: { onSignedIn: (admin: Admin) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState<LoginChallenge | null>(null);
  const [code, setCode] = useState("");
  const [method, setMethod] = useState<"otp" | "totp">("otp");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [canResend, setCanResend] = useState(false);

  async function submitPassword(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const c = await api.post<LoginChallenge>("/admin/auth/login", { email, password });
      setChallenge(c);
      setCanResend(false);
      setMethod("otp");
      setCode("");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function submitCode(e: FormEvent) {
    e.preventDefault();
    if (!challenge) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.post<VerifyResult>("/admin/auth/verify", { challenge: challenge.challenge, code, method });
      if (res.valid && res.admin) {
        onSignedIn(res.admin);
        return;
      }
      if (res.reason === "locked") {
        setChallenge(null);
        setError("Too many wrong codes. Sign-in is locked for 15 minutes.");
      } else if (res.reason === "expired") {
        setError("That code has expired. Send a new one.");
        setCanResend(true);
      } else {
        const left = res.attempts_left;
        setError(`That code isn't right.${left ? ` ${left} attempt${left === 1 ? "" : "s"} left.` : ""}`);
      }
      setCode("");
    } catch (err) {
      if (err instanceof ApiError && err.code === "challenge_expired") setChallenge(null);
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function resend(channel: "email" | null) {
    if (!challenge) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.post<{ channel_used: string; expires_in: number; resend_after: number }>("/admin/auth/resend", {
        challenge: challenge.challenge,
        channel,
      });
      setChallenge({ ...challenge, ...r });
      setCanResend(false);
      setMethod("otp");
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="card auth-card stack">
        <div className="row" style={{ gap: 12 }}>
          <img src="/favicon.svg" width={36} height={36} alt="" />
          <div>
            <h1 style={{ fontSize: 18 }}>MT OTP Hub</h1>
            <div className="muted" style={{ fontSize: 13 }}>Admin dashboard</div>
          </div>
        </div>

        {!challenge ? (
          <form className="stack" onSubmit={submitPassword}>
            <div className="field">
              <label htmlFor="email">Company email</label>
              <input id="email" className="input" type="email" autoComplete="username" autoFocus required value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="password">Password</label>
              <input id="password" className="input" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
            </div>
            <ErrorNote error={error} />
            <button type="submit" className="btn btn-primary" disabled={busy}>Continue</button>
          </form>
        ) : (
          <form className="stack" onSubmit={submitCode}>
            <div className="notice row" style={{ alignItems: "flex-start", flexWrap: "nowrap" }}>
              <Icon.shield size={18} style={{ flex: "none", marginTop: 1 }} />
              <div>
                {method === "totp"
                  ? "Enter the offline code shown in your MT Authenticator."
                  : challenge.channel_used === "push"
                    ? "We sent a notification to your MT Authenticator. Open it to see your code."
                    : `We emailed a code to ${email}.`}
                {method === "otp" && (
                  <div className="muted" style={{ fontSize: 12.5, marginTop: 4 }}>
                    The code expires in <Countdown seconds={challenge.expires_in} />.
                  </div>
                )}
              </div>
            </div>
            <div className="field">
              <label htmlFor="code">{method === "totp" ? "Offline code" : "6-digit code"}</label>
              <input
                id="code"
                className="input code-input"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]{6}"
                maxLength={6}
                required
                autoFocus
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
              />
            </div>
            <ErrorNote error={error} />
            <button type="submit" className="btn btn-primary" disabled={busy || code.length !== 6}>Verify and sign in</button>
            <div className="spread" style={{ fontSize: 13 }}>
              {canResend ? (
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => resend("email")} disabled={busy}>
                  Send another way (email)
                </button>
              ) : (
                <span className="muted">
                  Send another way in <Countdown seconds={challenge.resend_after} onDone={() => setCanResend(true)} />
                </span>
              )}
              {challenge.totp_available && (
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setMethod(method === "totp" ? "otp" : "totp")}>
                  {method === "totp" ? "Use the sent code" : "Use an offline code"}
                </button>
              )}
            </div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setChallenge(null); setError(null); }}>
              Back
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
