# @manchestertech/otp-hub (Node.js)

Client for the MT OTP Hub. Send a one-time code to a user and check what they typed, from any
Node.js service. Node 18.17+, no dependencies, ESM with TypeScript types.

**Server-side only.** The API key must never reach a browser or a mobile app bundle.

```bash
cd sdks/node && npm install && npm pack       # builds, then makes manchestertech-otp-hub-1.0.0.tgz
npm install /path/to/manchestertech-otp-hub-1.0.0.tgz   # in your service (or publish to your registry)
```

```ts
import { OtpHub, RateLimitedError } from "@manchestertech/otp-hub";

const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: process.env.OTP_HUB_KEY });
// or set MT_OTP_HUB_URL and MT_OTP_HUB_API_KEY and call new OtpHub()

// 1. Send. Goes to the user's MT Authenticator if they linked one, otherwise to the destination.
try {
  const sent = await hub.send({ userRef: "emp-1042", destination: "priya@example.com", purpose: "login", clientIp: req.ip });
  // keep sent.requestId; offer "Send another way" after sent.resendAfter seconds
} catch (e) {
  if (e instanceof RateLimitedError) tell(`Please wait ${e.retryAfter} seconds`); // e.code: resend_cooldown, rate_limited, locked
  else throw e;
}

// 2. Verify what the user typed.
const result = await hub.verify({ requestId, code: codeFromUser, clientIp: req.ip });
if (result.valid) signIn();
else if (result.reason === "locked") wait(result.retryAfter);
else tryAgain(result.attemptsLeft); // "invalid" or "expired"

// "Send another way":
await hub.send({ userRef: "emp-1042", destination: "+919876543210", purpose: "login", channel: "sms" });

// Offline codes from the MT Authenticator (app must have offline codes enabled):
await hub.verifyTotp({ userRef: "emp-1042", purpose: "login", code: codeFromUser });

// Link a user's MT Authenticator: render enrollment.enrollmentUri as a QR code.
const enrollment = await hub.enrollDevice({ userRef: "emp-1042" });

// Where is a code? queued, sent, delivered, verified, failed, expired, locked or replaced.
const { status } = await hub.status(requestId);

// Show the code in your own app's OTP section instead (app needs the "app" channel enabled).
const gate = await hub.sendToApp({ userRef: "parent-77", purpose: "gate_pass", message: "Gate pass for Ravi, out 12 Dec 5 PM" });
const { codes } = await hub.inbox("parent-77"); // server-side, only for the signed-in user
await hub.verify({ requestId: gate.requestId, code: codeTheWardenTyped });
```

**Purposes:** `login`, `signup`, `password_reset`, `payment`, `gate_pass`. **Channels:** `push`, `email`, `sms`,
`whatsapp`, `app` (the app inbox: used only by `sendToApp`, read with `inbox`).

Anyone with the API key can read the app inbox, so a code sent with `sendToApp` proves only that the
person was signed in to your app as that user.

**Errors** all extend `OtpHubError` with `status`, `code`, `message`, `retryAfter` and `fields`:
`AuthenticationError` (401), `PermissionDeniedError` (403), `NotFoundError` (404),
`ConflictError` (409), `InvalidRequestError` (400/422), `RateLimitedError` (429) and
`ServiceUnavailableError` (5xx, unreachable or timed out; default timeout 10 s).

`send` and `verify` are never retried automatically: a retried send would hit the resend
cooldown, and a retried verify would count as another attempt.

Tests: `npm test` (builds, then runs the Node test runner).
