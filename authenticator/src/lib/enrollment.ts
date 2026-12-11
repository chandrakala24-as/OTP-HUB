// Linking a phone: the hub shows `mtauth://enroll?hub=<url>&token=<token>&app=<name>` as a QR code
// (hub/hub/services/devices.py). The app creates a key, registers it and stores the account.
import * as Device from "expo-device";
import { Platform } from "react-native";

import { openSealed, type TotpConfig } from "./crypto";
import { HubRequestError, parseHubUrl, registerDevice } from "./hub";
import { agree, createDeviceKey, destroyKey, newLocalId } from "./keys";
import { getPushRegistration } from "./notifications";
import { toBase64 } from "./encoding";
import { saveAccount, type Account } from "./storage";

export interface Enrollment {
  hub: string;
  token: string;
  appName: string | null;
}

export type EnrollmentCheck = { ok: true; enrollment: Enrollment } | { ok: false; reason: string };

function decodeComponent(value: string): string {
  // The hub builds the link with Python's urlencode, which writes spaces as "+".
  return decodeURIComponent(value.replace(/\+/g, " "));
}

/** Validates link parameters, whether they came from a scanned QR code or a deep link. */
export function checkEnrollment(params: { hub?: string; token?: string; app?: string }): EnrollmentCheck {
  const hub = parseHubUrl(params.hub ?? "");
  if (!hub) return { ok: false, reason: "The code does not name a valid server address." };
  if (!hub.secure && !__DEV__) {
    return { ok: false, reason: "The server address must use https. Ask your administrator for a new code." };
  }
  const token = (params.token ?? "").trim();
  if (!/^[A-Za-z0-9_-]{10,100}$/.test(token)) {
    return { ok: false, reason: "The code's link token is missing or damaged. Ask for a new code." };
  }
  const appName = (params.app ?? "").replace(/\+/g, " ").trim().slice(0, 100) || null;
  return { ok: true, enrollment: { hub: hub.base, token, appName } };
}

export function parseEnrollmentUri(text: string): EnrollmentCheck {
  const match = /^mtauth:\/\/enroll\/?\?(.*)$/i.exec(text.trim());
  if (!match) return { ok: false, reason: "This QR code is not an MT Authenticator link code." };
  const params: Record<string, string> = {};
  for (const pair of match[1].split("&")) {
    const at = pair.indexOf("=");
    if (at <= 0) continue;
    try {
      params[decodeComponent(pair.slice(0, at))] = decodeComponent(pair.slice(at + 1));
    } catch {
      return { ok: false, reason: "This QR code is damaged. Ask for a new code." };
    }
  }
  return checkEnrollment(params);
}

export function hubHost(hub: string): string {
  return hub.replace(/^https?:\/\//, "");
}

function isTotpConfig(value: unknown): value is TotpConfig {
  const v = value as TotpConfig;
  return (
    typeof v?.secret === "string" &&
    typeof v.period === "number" &&
    v.period > 0 &&
    typeof v.digits === "number" &&
    v.digits >= 6 &&
    v.digits <= 10 &&
    typeof v.algorithm === "string"
  );
}

export interface EnrollResult {
  account: Account;
  pushProblem: string | null;
}

export async function enroll(enrollment: Enrollment): Promise<EnrollResult> {
  const push = await getPushRegistration();
  const id = newLocalId();
  const key = await createDeviceKey(id);
  try {
    const response = await registerDevice(enrollment.hub, key.ref, {
      enrollment_token: enrollment.token,
      platform: Platform.OS === "ios" ? "ios" : "android",
      push_provider: push.provider,
      push_token: push.token,
      public_key: toBase64(key.publicKey),
      device_name: (Device.deviceName ?? Device.modelName ?? "").slice(0, 100) || null,
    });

    let totp: TotpConfig | null = null;
    if (response.totp) {
      try {
        const plain = await openSealed(response.totp, (epk) => agree(key.ref, epk), `totp:${response.device_id}`);
        const parsed: unknown = JSON.parse(plain);
        if (isTotpConfig(parsed)) totp = parsed;
      } catch {
        // The phone is registered either way; it just won't show offline codes.
      }
    }

    const account: Account = {
      id,
      deviceId: response.device_id,
      hub: enrollment.hub,
      appId: response.app.id,
      appName: response.app.name,
      userRef: response.user_ref,
      key: key.ref,
      pushProvider: push.provider,
      pushToken: push.token,
      totp,
      linkedAt: Date.now(),
    };
    await saveAccount(account);
    return { account, pushProblem: push.problem };
  } catch (error) {
    await destroyKey(key.ref).catch(() => undefined);
    if (error instanceof HubRequestError && error.code === "invalid_enrollment") {
      throw new HubRequestError(error.status, error.code, "This code has expired or was already used. Ask for a new one.");
    }
    throw error;
  }
}
