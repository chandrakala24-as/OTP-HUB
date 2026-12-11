import { router, Stack, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Alert, ScrollView, StyleSheet, Text, View } from "react-native";

import { hubHost } from "../../lib/enrollment";
import { HubRequestError } from "../../lib/hub";
import { describeKeyStorage } from "../../lib/keys";
import { useAccounts } from "../../state/accounts";
import { Button, Card, Notice } from "../../ui/components";
import { useTheme } from "../../ui/theme";

function Row({ label, value }: { label: string; value: string }) {
  const t = useTheme();
  return (
    <View style={styles.row} accessible accessibilityLabel={`${label}: ${value}`}>
      <Text style={[styles.label, { color: t.ink2 }]}>{label}</Text>
      <Text style={[styles.value, { color: t.ink }]} selectable>
        {value}
      </Text>
    </View>
  );
}

function pushLabel(provider: string): string {
  if (provider === "fcm") return "On (Firebase Cloud Messaging)";
  if (provider === "apns") return "On (Apple Push Notification service)";
  return "Off: codes arrive when you open the app";
}

export default function AccountDetails() {
  const t = useTheme();
  const { id } = useLocalSearchParams<{ id: string }>();
  const { accounts, removeAccount } = useAccounts();
  const account = accounts.find((a) => a.id === id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!account) {
    return (
      <View style={[styles.content, { backgroundColor: t.page }]}>
        <Notice tone="info" title="This account is no longer on the phone" />
        <Button label="Back to codes" kind="secondary" onPress={() => router.replace("/")} />
      </View>
    );
  }

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await removeAccount(account.id);
      router.replace("/");
    } catch (e) {
      setBusy(false);
      setError(
        e instanceof HubRequestError
          ? `${e.message} The phone is still linked; try again when you are online.`
          : "The phone could not be removed. Try again.",
      );
    }
  };

  const confirmRemove = () =>
    Alert.alert(
      "Remove this phone?",
      `${account.appName} will stop sending codes here and the key on this phone is deleted. You'll get codes by email or SMS until you link a phone again.`,
      [
        { text: "Cancel", style: "cancel" },
        { text: "Remove", style: "destructive", onPress: () => void remove() },
      ],
    );

  return (
    <ScrollView contentContainerStyle={[styles.content, { backgroundColor: t.page }]}>
      <Stack.Screen options={{ title: account.appName }} />
      {account.removedByHub ? (
        <Notice tone="warning" title="This phone was removed">
          {`The server no longer accepts this phone for ${account.appName}, for example because an administrator removed it. Remove the account here, then link again if you still need codes.`}
        </Notice>
      ) : null}
      <Card>
        <Row label="Signed in as" value={account.userRef} />
        <Row label="Server" value={hubHost(account.hub)} />
        <Row label="Notifications" value={pushLabel(account.pushProvider)} />
        <Row label="Offline codes" value={account.totp ? "Available" : "Not set up for this app"} />
        <Row label="Key stored in" value={describeKeyStorage(account.key)} />
        <Row label="Linked" value={new Date(account.linkedAt).toLocaleString()} />
        <Row label="Device ID" value={account.deviceId} />
      </Card>
      {error ? <Notice tone="bad" title="Not removed">{error}</Notice> : null}
      <Button
        label="Remove this phone"
        kind="danger"
        busy={busy}
        onPress={confirmRemove}
        accessibilityHint="Stops codes for this app on this phone"
      />
      <Text style={[styles.fine, { color: t.ink2 }]}>
        Lost a phone? Ask an administrator to remove it in the admin dashboard; it then stops receiving codes.
      </Text>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { padding: 16, gap: 14, flexGrow: 1 },
  row: { gap: 2, paddingVertical: 4 },
  label: { fontSize: 13, fontWeight: "600" },
  value: { fontSize: 16 },
  fine: { fontSize: 13, lineHeight: 19 },
});
