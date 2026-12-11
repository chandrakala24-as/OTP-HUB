// Push setup. The hub's push only says "you have a new code for <app>" and carries
// {type: "otp", request_id, device_id}; the code itself is always fetched over a signed request.
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import { AndroidImportance, AndroidNotificationVisibility } from "expo-notifications";
import { Platform } from "react-native";

import type { PushProvider } from "./storage";

export const OTP_CHANNEL_ID = "otp";

export interface OtpPush {
  requestId: string;
  deviceId: string;
}

/** Finds {type: "otp", request_id, device_id} in the shapes FCM, APNs and expo-notifications use. */
export function otpPushFrom(value: unknown, depth = 0): OtpPush | null {
  if (depth > 4 || value === null || value === undefined) return null;
  if (typeof value === "string") {
    if (!value.startsWith("{")) return null;
    try {
      return otpPushFrom(JSON.parse(value), depth + 1);
    } catch {
      return null;
    }
  }
  if (typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (record.type === "otp" && typeof record.request_id === "string" && typeof record.device_id === "string") {
    return { requestId: record.request_id, deviceId: record.device_id };
  }
  for (const key of ["data", "dataString", "body", "payload", "notification", "request", "content", "trigger", "remoteMessage"]) {
    const found = otpPushFrom(record[key], depth + 1);
    if (found) return found;
  }
  return null;
}

let configured = false;

export async function configureNotifications(): Promise<void> {
  if (configured) return;
  configured = true;
  Notifications.setNotificationHandler({
    // In the foreground the code appears in the app; the banner just points there.
    handleNotification: async () => ({
      shouldShowBanner: true,
      shouldShowList: false,
      shouldPlaySound: true,
      shouldSetBadge: false,
    }),
  });
  if (Platform.OS === "android") {
    await Notifications.setNotificationChannelAsync(OTP_CHANNEL_ID, {
      name: "Sign-in codes",
      description: "Tells you when a company app has sent you a code",
      importance: AndroidImportance.HIGH,
      lockscreenVisibility: AndroidNotificationVisibility.PUBLIC,
      vibrationPattern: [0, 200, 100, 200],
    });
  }
}

export interface PushRegistration {
  provider: PushProvider;
  token: string | null;
  /** Why push is off, to show the user; null when push works. */
  problem: string | null;
}

export function providerFor(tokenType: string): PushProvider {
  if (tokenType === "android") return "fcm";
  if (tokenType === "ios") return "apns";
  return "none";
}

/** The raw FCM/APNs token the hub sends to directly (not an Expo push token). */
export async function getPushRegistration(): Promise<PushRegistration> {
  if (Platform.OS === "web") return { provider: "none", token: null, problem: "Push is not available on the web." };
  if (!Device.isDevice) {
    return { provider: "none", token: null, problem: "Push needs a real phone, so codes arrive when you open the app." };
  }
  try {
    await configureNotifications();
    let permission = await Notifications.getPermissionsAsync();
    if (!permission.granted && permission.canAskAgain) permission = await Notifications.requestPermissionsAsync();
    if (!permission.granted) {
      return {
        provider: "none",
        token: null,
        problem: "Notifications are off, so codes only arrive when you open the app. You can turn them on in Settings.",
      };
    }
    const token = await Notifications.getDevicePushTokenAsync();
    const provider = providerFor(token.type);
    if (provider === "none" || typeof token.data !== "string") {
      return { provider: "none", token: null, problem: "This phone did not give a push token." };
    }
    return { provider, token: token.data, problem: null };
  } catch {
    return {
      provider: "none",
      token: null,
      problem: "Push could not be set up on this build, so codes arrive when you open the app.",
    };
  }
}
