// Signed calls to the hub's device API (hub/hub/api/devices.py).
import { getRandomBytes } from "expo-crypto";

import { signingString, type SealedBox } from "./crypto";
import { toBase64, toHex, utf8Encode } from "./encoding";
import { sign, type KeyRef } from "./keys";

export interface Signer {
  hub: string;
  deviceId: string | null;
  key: KeyRef;
}

export class HubRequestError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryAfter?: number,
  ) {
    super(message);
    this.name = "HubRequestError";
  }

  /** The hub no longer knows this phone (removed from the dashboard or by another app). */
  get deviceRemoved(): boolean {
    return this.status === 401 && this.code === "unauthorized";
  }
}

export interface HubUrl {
  /** Origin plus any path prefix, no trailing slash. */
  base: string;
  basePath: string;
  secure: boolean;
}

export function parseHubUrl(raw: string): HubUrl | null {
  const m = /^(https?):\/\/([^/?#\s@]+)(\/[^?#\s]*)?$/i.exec(raw.trim());
  if (!m) return null;
  const scheme = m[1].toLowerCase();
  const basePath = (m[3] ?? "").replace(/\/+$/, "");
  return { base: `${scheme}://${m[2].toLowerCase()}${basePath}`, basePath, secure: scheme === "https" };
}

// Seconds to add to the phone clock to get the hub's clock. Requests carry a timestamp the hub
// checks against its own clock (±5 minutes) and code countdowns use the hub's expiry times.
const clockOffsets = new Map<string, number>();

/** The hub's clock, in unix seconds, at phone time `phoneMs` (default: now). */
export function hubNow(hub: string, phoneMs: number = Date.now()): number {
  return phoneMs / 1000 + (clockOffsets.get(hub) ?? 0);
}

export function noteServerTime(hub: string, serverSeconds: number): void {
  const offset = serverSeconds - Date.now() / 1000;
  const known = clockOffsets.get(hub);
  // Server times have one-second resolution; ignore jitter so countdowns do not jump.
  if (known === undefined || Math.abs(known - offset) > 2) clockOffsets.set(hub, offset);
}

function noteDateHeader(hub: string, res: Response): void {
  const header = res.headers.get("date");
  const parsed = header ? Date.parse(header) : NaN;
  if (!Number.isNaN(parsed)) noteServerTime(hub, parsed / 1000);
}

async function fetchWithTimeout(url: string, init: RequestInit, timeoutMs: number): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function readError(res: Response): Promise<HubRequestError> {
  let code = "error";
  let message = `The server answered ${res.status}.`;
  let retryAfter: number | undefined;
  try {
    const body = (await res.json()) as { error?: { code?: string; message?: string; retry_after?: number } };
    code = body.error?.code ?? code;
    message = body.error?.message ?? message;
    retryAfter = body.error?.retry_after;
  } catch {
    // Not JSON (a proxy error page, for example): keep the generic message.
  }
  return new HubRequestError(res.status, code, message, retryAfter);
}

export async function signedRequest<T>(
  signer: Signer,
  method: "GET" | "POST" | "PATCH" | "DELETE",
  path: string,
  body?: unknown,
  retryOnClockSkew = true,
): Promise<T | null> {
  const url = parseHubUrl(signer.hub);
  if (!url) throw new HubRequestError(0, "bad_hub", "This account has an invalid server address.");
  const bodyText = body === undefined ? "" : JSON.stringify(body);
  const timestamp = String(Math.floor(hubNow(url.base)));
  const nonce = toHex(getRandomBytes(16));
  // The hub verifies against the path it receives, so the base path must reach it unchanged.
  const message = signingString(method, url.basePath + path, timestamp, nonce, signer.deviceId, utf8Encode(bodyText));
  const headers: Record<string, string> = {
    Accept: "application/json",
    "X-Timestamp": timestamp,
    "X-Nonce": nonce,
    "X-Signature": toBase64(await sign(signer.key, message)),
  };
  if (signer.deviceId) headers["X-Device-Id"] = signer.deviceId;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetchWithTimeout(url.base + path, { method, headers, body: body === undefined ? undefined : bodyText }, 15000);
  } catch {
    throw new HubRequestError(0, "network", "Can't reach the server. Check your internet connection.");
  }
  noteDateHeader(url.base, res);
  if (res.ok) {
    if (res.status === 204) return null;
    return (await res.json()) as T;
  }
  const error = await readError(res);
  // The phone clock was too far off: the Date header has now corrected the offset, so retry once.
  if (retryOnClockSkew && error.code === "stale_request") {
    return signedRequest<T>(signer, method, path, body, false);
  }
  throw error;
}

export interface RegisterRequest {
  enrollment_token: string;
  platform: "android" | "ios";
  push_provider: "fcm" | "apns" | "none";
  push_token: string | null;
  public_key: string;
  device_name: string | null;
}

export interface RegisterResponse {
  device_id: string;
  app: { id: string; name: string };
  user_ref: string;
  totp: SealedBox | null;
}

export interface PendingCode {
  request_id: string;
  app_name: string;
  purpose: string;
  purpose_label: string;
  expires_at: number;
  sealed: SealedBox;
}

export interface PendingResponse {
  codes: PendingCode[];
  server_time: number;
}

export async function registerDevice(hub: string, key: KeyRef, request: RegisterRequest): Promise<RegisterResponse> {
  const result = await signedRequest<RegisterResponse>({ hub, deviceId: null, key }, "POST", "/v1/devices/register", request);
  if (!result) throw new HubRequestError(0, "empty", "The server sent an empty reply.");
  return result;
}

export async function fetchPending(signer: Signer): Promise<PendingResponse> {
  const result = await signedRequest<PendingResponse>(signer, "GET", "/v1/devices/pending");
  const pending = result ?? { codes: [], server_time: Math.floor(Date.now() / 1000) };
  noteServerTime(parseHubUrl(signer.hub)?.base ?? signer.hub, pending.server_time);
  return pending;
}

export async function acknowledge(signer: Signer, requestId: string): Promise<void> {
  await signedRequest(signer, "POST", `/v1/devices/ack/${encodeURIComponent(requestId)}`);
}

export async function updateDevice(
  signer: Signer,
  patch: { push_token?: string | null; push_provider?: "fcm" | "apns" | "none"; device_name?: string },
): Promise<void> {
  await signedRequest(signer, "PATCH", `/v1/devices/${encodeURIComponent(signer.deviceId ?? "")}`, patch);
}

export async function removeDevice(signer: Signer): Promise<void> {
  await signedRequest(signer, "DELETE", `/v1/devices/${encodeURIComponent(signer.deviceId ?? "")}`);
}
