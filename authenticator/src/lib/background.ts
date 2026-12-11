// Runs when a push arrives while the app is in the background (best effort: the OS may skip it).
// It fetches and opens the waiting code with this phone's key and acknowledges receipt, so the
// hub does not fall back to email/SMS. A code this phone cannot open is never acknowledged. The
// code stays on the hub until it expires and is shown when the user opens the app.
// Imported from index.ts so the task is defined before the app renders.
import * as Notifications from "expo-notifications";
import * as TaskManager from "expo-task-manager";
import { Platform } from "react-native";

import { pullCodes } from "./codes";
import { otpPushFrom } from "./notifications";
import { findAccountByDeviceId } from "./storage";

export const BACKGROUND_PUSH_TASK = "mt-otp-background-push";

if (Platform.OS !== "web") {
  TaskManager.defineTask<Notifications.NotificationTaskPayload>(BACKGROUND_PUSH_TASK, async ({ data, error }) => {
    if (error) return Notifications.BackgroundNotificationTaskResult.Failed;
    if (data && typeof data === "object" && "actionIdentifier" in data) {
      return Notifications.BackgroundNotificationTaskResult.NoData; // A tap; the app handles it on open.
    }
    const push = otpPushFrom(data);
    if (!push) return Notifications.BackgroundNotificationTaskResult.NoData;
    try {
      const account = await findAccountByDeviceId(push.deviceId);
      if (!account || account.removedByHub) return Notifications.BackgroundNotificationTaskResult.NoData;
      const codes = await pullCodes(account);
      return codes.some((c) => c.requestId === push.requestId)
        ? Notifications.BackgroundNotificationTaskResult.NewData
        : Notifications.BackgroundNotificationTaskResult.NoData;
    } catch {
      return Notifications.BackgroundNotificationTaskResult.Failed;
    }
  });

  Notifications.registerTaskAsync(BACKGROUND_PUSH_TASK).catch(() => {
    // Not available in this build (Expo Go, for example); foreground delivery still works.
  });
}
