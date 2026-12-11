import { errorFromResponse, ServiceUnavailableError } from "./errors.js";
import type {
  EnrollDeviceInput,
  Enrollment,
  Inbox,
  OtpStatus,
  Purpose,
  SendInput,
  SendResult,
  SendToAppInput,
  VerifyInput,
  VerifyResult,
  VerifyTotpInput,
} from "./types.js";

export const VERSION = "1.0.0";

export interface OtpHubOptions {
  /** e.g. "https://otp.example.com". Defaults to the MT_OTP_HUB_URL environment variable. */
  baseUrl?: string;
  /** The app's API key. Defaults to MT_OTP_HUB_API_KEY. Server-side only: never ship it to a browser. */
  apiKey?: string;
  /** Per-request timeout. Default 10 000 ms. */
  timeoutMs?: number;
  /** Custom fetch (tests, proxies). Defaults to the global fetch (Node 18+). */
  fetch?: typeof fetch;
}

type Json = Record<string, unknown>;

function env(name: string): string | undefined {
  return (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env?.[name];
}

const date = (value: unknown): Date => new Date(String(value));
const unixDate = (value: unknown): Date => new Date(Number(value) * 1000);
const maybeDate = (value: unknown): Date | null => (value ? new Date(String(value)) : null);

/**
 * Client for the MT OTP Hub company-app API.
 *
 *     const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: process.env.OTP_HUB_KEY });
 *     const sent = await hub.send({ userRef: "emp-1042", destination: "priya@example.com", purpose: "login" });
 *     const result = await hub.verify({ requestId: sent.requestId, code: codeFromUser });
 *     if (result.valid) signIn();
 *
 *     // Codes shown in your own app's OTP section instead (channel "app"):
 *     await hub.sendToApp({ userRef: "parent-77", purpose: "gate_pass", message: "Gate pass for Ravi, out 12 Dec 5 PM" });
 *     const { codes } = await hub.inbox("parent-77"); // from your server, for the signed-in user only
 *
 * `send` and `verify` are never retried automatically: a retried send hits the resend cooldown,
 * and a retried verify counts as another attempt.
 */
export class OtpHub {
  readonly baseUrl: string;
  readonly #apiKey: string;
  readonly #timeoutMs: number;
  readonly #fetch: typeof fetch;

  constructor(options: OtpHubOptions = {}) {
    const baseUrl = options.baseUrl ?? env("MT_OTP_HUB_URL");
    const apiKey = options.apiKey ?? env("MT_OTP_HUB_API_KEY");
    if (!baseUrl) throw new TypeError("Give baseUrl, or set MT_OTP_HUB_URL");
    if (!apiKey) throw new TypeError("Give apiKey, or set MT_OTP_HUB_API_KEY");
    const f = options.fetch ?? globalThis.fetch;
    if (!f) throw new TypeError("No fetch available: use Node 18+ or pass options.fetch");
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.#apiKey = apiKey;
    this.#timeoutMs = options.timeoutMs ?? 10_000;
    this.#fetch = f;
  }

  /** Never reveal the key when logged. */
  toJSON(): Json {
    return { baseUrl: this.baseUrl, apiKey: `${this.#apiKey.slice(0, 12)}…` };
  }

  /** Create a code and deliver it: push to the MT Authenticator first if linked, else `destination`. */
  async send(input: SendInput): Promise<SendResult> {
    const body: Json = { user_ref: input.userRef, destination: input.destination, purpose: input.purpose };
    if (input.channel) body.channel = input.channel;
    if (input.clientIp) body.client_ip = input.clientIp;
    return this.#send(body);
  }

  /**
   * Create a code that is shown only in your own app's OTP section (channel "app"); read it with `inbox()`.
   * No email or phone is needed.
   */
  async sendToApp(input: SendToAppInput): Promise<SendResult> {
    const body: Json = { user_ref: input.userRef, purpose: input.purpose, channel: "app" };
    if (input.message) body.message = input.message;
    if (input.clientIp) body.client_ip = input.clientIp;
    return this.#send(body);
  }

  /**
   * Live codes sent with `sendToApp` to this user. Call it from your server, only for the user who is
   * signed in, and show the codes to that user alone.
   */
  async inbox(userRef: string, purpose?: Purpose): Promise<Inbox> {
    const query = new URLSearchParams({ user_ref: userRef });
    if (purpose) query.set("purpose", purpose);
    const data = await this.#call("GET", `/v1/otp/inbox?${query}`);
    const codes = (data.codes as Json[] | undefined) ?? [];
    return {
      serverTime: unixDate(data.server_time),
      codes: codes.map((c) => ({
        requestId: String(c.request_id),
        code: String(c.code),
        purpose: String(c.purpose),
        purposeLabel: String(c.purpose_label),
        message: (c.message as string | null) ?? null,
        appName: String(c.app_name),
        createdAt: unixDate(c.created_at),
        expiresAt: unixDate(c.expires_at),
        expiresIn: Number(c.expires_in),
      })),
    };
  }

  /** Check what the user typed, by `requestId` (or `userRef` + `purpose` for their latest code). */
  async verify(input: VerifyInput): Promise<VerifyResult> {
    if (!input.requestId && !(input.userRef && input.purpose)) throw new TypeError("Give requestId, or userRef and purpose");
    return this.#verify({ code: input.code, requestId: input.requestId, userRef: input.userRef, purpose: input.purpose, clientIp: input.clientIp }, "otp");
  }

  /** Check an offline code from the MT Authenticator (the app must have TOTP enabled). */
  async verifyTotp(input: VerifyTotpInput): Promise<VerifyResult> {
    return this.#verify({ ...input, requestId: undefined }, "totp");
  }

  /** Where a code is: queued, sent, delivered, verified, failed, expired, locked or replaced. */
  async status(requestId: string): Promise<OtpStatus> {
    const data = await this.#call("GET", `/v1/otp/status/${encodeURIComponent(requestId)}`);
    const events = (data.events as Json[] | undefined) ?? [];
    return {
      requestId: String(data.request_id),
      purpose: String(data.purpose),
      status: data.status as OtpStatus["status"],
      channelUsed: (data.channel_used as string | null) ?? null,
      createdAt: date(data.created_at),
      expiresAt: date(data.expires_at),
      deliveredAt: maybeDate(data.delivered_at),
      verifiedAt: maybeDate(data.verified_at),
      events: events.map((e) => ({
        event: String(e.event),
        channel: (e.channel as string | null) ?? null,
        createdAt: date(e.created_at),
        detail: (e.detail as Record<string, unknown>) ?? {},
      })),
    };
  }

  /** Start linking the user's MT Authenticator: show `enrollmentUri` as a QR code. */
  async enrollDevice(input: EnrollDeviceInput): Promise<Enrollment> {
    const body: Json = { user_ref: input.userRef };
    if (input.destination) body.destination = input.destination;
    const data = await this.#call("POST", "/v1/devices/enrollment", body);
    return { enrollmentToken: String(data.enrollment_token), enrollmentUri: String(data.enrollment_uri), expiresIn: Number(data.expires_in) };
  }

  async #send(body: Json): Promise<SendResult> {
    const data = await this.#call("POST", "/v1/otp/send", body);
    return {
      requestId: String(data.request_id),
      channelUsed: String(data.channel_used),
      expiresIn: Number(data.expires_in),
      resendAfter: Number(data.resend_after),
    };
  }

  async #verify(
    input: { code: string; requestId?: string; userRef?: string; purpose?: string; clientIp?: string },
    method: "otp" | "totp",
  ): Promise<VerifyResult> {
    const body: Json = { code: String(input.code).trim(), method };
    if (input.requestId) body.request_id = input.requestId;
    if (input.userRef) body.user_ref = input.userRef;
    if (input.purpose) body.purpose = input.purpose;
    if (input.clientIp) body.client_ip = input.clientIp;
    const data = await this.#call("POST", "/v1/otp/verify", body);
    const result: VerifyResult = { valid: Boolean(data.valid), reason: data.reason as VerifyResult["reason"] };
    if (data.request_id != null) result.requestId = String(data.request_id);
    if (data.attempts_left != null) result.attemptsLeft = Number(data.attempts_left);
    if (data.retry_after != null) result.retryAfter = Number(data.retry_after);
    return result;
  }

  async #call(method: "GET" | "POST", path: string, body?: Json): Promise<Json> {
    let response: Response;
    try {
      response = await this.#fetch(this.baseUrl + path, {
        method,
        headers: {
          "X-API-Key": this.#apiKey,
          Accept: "application/json",
          "User-Agent": `mt-otp-hub-node/${VERSION}`,
          ...(body ? { "Content-Type": "application/json" } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
        signal: AbortSignal.timeout(this.#timeoutMs),
      });
    } catch (cause) {
      const what = (cause as Error)?.name === "TimeoutError" ? "timed out" : "failed";
      throw new ServiceUnavailableError(`Could not reach the OTP hub (request ${what})`, { code: "unreachable", cause });
    }
    let data: unknown = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) throw errorFromResponse(response.status, data, response.headers.get("Retry-After"));
    if (data === null || typeof data !== "object") {
      throw new ServiceUnavailableError("The hub sent an unreadable answer", { status: response.status, code: "bad_response" });
    }
    return data as Json;
  }
}
