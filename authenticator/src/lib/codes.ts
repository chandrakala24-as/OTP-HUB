// Fetching codes: GET /v1/devices/pending (signed), open each sealed box with this phone's key,
// then acknowledge so the hub's Delivery Tracker marks the code delivered and skips the fallback.
import { openSealed } from "./crypto";
import { acknowledge, fetchPending, HubRequestError, type PendingCode } from "./hub";
import { agree } from "./keys";
import type { Account } from "./storage";

export interface LiveCode {
  requestId: string;
  accountId: string;
  hub: string;
  appName: string;
  purpose: string;
  purposeLabel: string;
  code: string;
  /** Unix seconds on the hub's clock. */
  expiresAt: number;
}

interface SealedCode {
  code: string;
  request_id: string;
  app: string;
  purpose: string;
  expires_at: number;
}

async function openCode(account: Account, item: PendingCode): Promise<LiveCode | null> {
  try {
    const plain = await openSealed(item.sealed, (epk) => agree(account.key, epk), `${item.request_id}:${account.deviceId}`);
    const sealed = JSON.parse(plain) as SealedCode;
    // The sealed copy is authoritative: it must name the same request as the envelope.
    if (sealed.request_id !== item.request_id || !/^\d{4,10}$/.test(sealed.code)) return null;
    return {
      requestId: item.request_id,
      accountId: account.id,
      hub: account.hub,
      appName: item.app_name,
      purpose: sealed.purpose,
      purposeLabel: item.purpose_label,
      code: sealed.code,
      expiresAt: sealed.expires_at,
    };
  } catch {
    return null; // Not openable with this key: never show it.
  }
}

// Acks already sent in this app session (the hub accepts repeats, this just saves requests).
const acked = new Set<string>();

export async function ackOnce(account: Account, requestId: string): Promise<void> {
  if (acked.has(requestId)) return;
  try {
    await acknowledge(account, requestId);
    acked.add(requestId);
  } catch (error) {
    // 404: already used or expired, nothing left to confirm.
    if (error instanceof HubRequestError && error.status === 404) acked.add(requestId);
    else throw error;
  }
}

export async function pullCodes(account: Account): Promise<LiveCode[]> {
  const pending = await fetchPending(account);
  const opened = await Promise.all(pending.codes.map((item) => openCode(account, item)));
  const codes = opened.filter((c): c is LiveCode => c !== null);
  await Promise.allSettled(codes.map((c) => ackOnce(account, c.requestId)));
  return codes;
}
