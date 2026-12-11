// Request shapes and error handling with a fake fetch (no hub needed).
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AuthenticationError,
  InvalidRequestError,
  OtpHub,
  RateLimitedError,
  ServiceUnavailableError,
} from "../dist/index.js";

const KEY = "mtk_1a2b3c4d_secret-part-of-the-key";

function fakeFetch(handler) {
  const calls = [];
  const f = async (url, init) => {
    calls.push({ url, init, body: init.body ? JSON.parse(init.body) : undefined });
    const { status = 200, json, headers = {} } = await handler(url, init);
    return new Response(json === undefined ? "oops" : JSON.stringify(json), { status, headers });
  };
  return { f, calls };
}

test("send and verify build the documented requests", async () => {
  const { f, calls } = fakeFetch((url) =>
    url.endsWith("/send")
      ? { json: { request_id: "r-1", channel_used: "push", expires_in: 300, resend_after: 60 } }
      : { json: { valid: true, reason: "verified", request_id: "r-1" } },
  );
  const hub = new OtpHub({ baseUrl: "https://otp.example.com/", apiKey: KEY, fetch: f });
  const sent = await hub.send({ userRef: "emp-1", destination: "priya@example.com", purpose: "login", clientIp: "203.0.113.7" });
  const result = await hub.verify({ requestId: sent.requestId, code: " 123456 " });

  assert.deepEqual(sent, { requestId: "r-1", channelUsed: "push", expiresIn: 300, resendAfter: 60 });
  assert.deepEqual(result, { valid: true, reason: "verified", requestId: "r-1" });
  assert.equal(calls[0].url, "https://otp.example.com/v1/otp/send");
  assert.equal(calls[0].init.headers["X-API-Key"], KEY);
  assert.deepEqual(calls[0].body, { user_ref: "emp-1", destination: "priya@example.com", purpose: "login", client_ip: "203.0.113.7" });
  assert.deepEqual(calls[1].body, { code: "123456", method: "otp", request_id: "r-1" });
});

test("TOTP and latest-code verification", async () => {
  const { f, calls } = fakeFetch(() => ({ json: { valid: false, reason: "invalid", attempts_left: 2 } }));
  const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: KEY, fetch: f });
  const totp = await hub.verifyTotp({ userRef: "emp-1", purpose: "login", code: "654321" });
  const latest = await hub.verify({ userRef: "emp-1", purpose: "payment", code: "123456" });
  assert.equal(totp.valid, false);
  assert.equal(latest.attemptsLeft, 2);
  assert.deepEqual(calls[0].body, { code: "654321", method: "totp", user_ref: "emp-1", purpose: "login" });
  assert.deepEqual(calls[1].body, { code: "123456", method: "otp", user_ref: "emp-1", purpose: "payment" });
  await assert.rejects(() => hub.verify({ code: "123456" }), TypeError);
});

test("status converts timestamps to Dates", async () => {
  const { f } = fakeFetch(() => ({
    json: {
      request_id: "r-1", purpose: "login", status: "verified", channel_used: "email",
      created_at: "2026-12-05T10:00:00Z", expires_at: "2026-12-05T10:05:00Z", delivered_at: null, verified_at: "2026-12-05T10:01:00Z",
      events: [{ event: "requested", channel: "email", created_at: "2026-12-05T10:00:00Z", detail: {} }],
    },
  }));
  const status = await new OtpHub({ baseUrl: "https://otp.example.com", apiKey: KEY, fetch: f }).status("r-1");
  assert.equal(status.verifiedAt.toISOString(), "2026-12-05T10:01:00.000Z");
  assert.equal(status.deliveredAt, null);
  assert.equal(status.events[0].createdAt instanceof Date, true);
});

test("errors are typed and carry retryAfter", async () => {
  const { f } = fakeFetch((url) => {
    if (url.endsWith("/send")) return { status: 429, headers: { "Retry-After": "42" }, json: { error: { code: "resend_cooldown", message: "Wait" } } };
    if (url.includes("/status/")) return { status: 401, json: { error: { code: "invalid_api_key", message: "The API key is not valid" } } };
    return { status: 422, json: { error: { code: "validation_error", message: "The request is not valid.", fields: [{ field: "destination", problem: "bad" }] } } };
  });
  const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: KEY, fetch: f });
  await assert.rejects(() => hub.send({ userRef: "u", destination: "a@b.co", purpose: "login" }), (err) => {
    assert.ok(err instanceof RateLimitedError);
    assert.equal(err.code, "resend_cooldown");
    assert.equal(err.retryAfter, 42);
    assert.equal(err.name, "RateLimitedError");
    return true;
  });
  await assert.rejects(() => hub.status("r-1"), AuthenticationError);
  await assert.rejects(() => hub.enrollDevice({ userRef: "u" }), (err) => err instanceof InvalidRequestError && err.fields[0].field === "destination");
});

test("unreachable hub, bad gateways and timeouts become ServiceUnavailableError", async () => {
  const down = async () => { throw new TypeError("fetch failed"); };
  const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: KEY, fetch: down });
  await assert.rejects(() => hub.status("r-1"), (err) => err instanceof ServiceUnavailableError && err.code === "unreachable");

  const { f } = fakeFetch(() => ({ status: 502 }));
  await assert.rejects(() => new OtpHub({ baseUrl: "https://x", apiKey: KEY, fetch: f }).status("r"), (err) => err instanceof ServiceUnavailableError && err.status === 502);

  const slow = (_url, init) => new Promise((_, reject) => init.signal.addEventListener("abort", () => reject(init.signal.reason)));
  await assert.rejects(() => new OtpHub({ baseUrl: "https://x", apiKey: KEY, fetch: slow, timeoutMs: 20 }).status("r"), /timed out/);
});

test("the key is never serialised and settings come from the environment", () => {
  const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: KEY, fetch: async () => new Response("{}") });
  assert.ok(!JSON.stringify(hub).includes("secret-part"));
  process.env.MT_OTP_HUB_URL = "https://env.example.com";
  process.env.MT_OTP_HUB_API_KEY = KEY;
  try {
    assert.equal(new OtpHub().baseUrl, "https://env.example.com");
  } finally {
    delete process.env.MT_OTP_HUB_URL;
    delete process.env.MT_OTP_HUB_API_KEY;
  }
  assert.throws(() => new OtpHub(), TypeError);
});

test("sendToApp and inbox use the app channel", async () => {
  const { f, calls } = fakeFetch((url) =>
    url.includes("/inbox")
      ? {
          json: {
            server_time: 1765530000,
            codes: [{
              request_id: "r-9", code: "482913", purpose: "gate_pass", purpose_label: "gate pass approval",
              message: "Gate pass for Ravi", app_name: "ERP", created_at: 1765529990, expires_at: 1765530590, expires_in: 590,
            }],
          },
        }
      : { json: { request_id: "r-9", channel_used: "app", expires_in: 600, resend_after: 60 } },
  );
  const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: KEY, fetch: f });
  const sent = await hub.sendToApp({ userRef: "parent-77", purpose: "gate_pass", message: "Gate pass for Ravi" });
  const inbox = await hub.inbox("parent-77", "gate_pass");

  assert.equal(sent.channelUsed, "app");
  assert.deepEqual(calls[0].body, { user_ref: "parent-77", purpose: "gate_pass", channel: "app", message: "Gate pass for Ravi" });
  assert.equal(calls[1].url, "https://otp.example.com/v1/otp/inbox?user_ref=parent-77&purpose=gate_pass");
  assert.equal(calls[1].init.method, "GET");
  assert.equal(inbox.codes[0].code, "482913");
  assert.equal(inbox.codes[0].purposeLabel, "gate pass approval");
  assert.equal(inbox.codes[0].expiresAt.toISOString(), new Date(1765530590 * 1000).toISOString());
  assert.equal(inbox.serverTime.getTime(), 1765530000 * 1000);
});
