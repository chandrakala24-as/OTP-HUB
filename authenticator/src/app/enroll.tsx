// Reached from a scanned code or directly from an mtauth://enroll?... link. A link can come from
// anywhere, so nothing happens until the user has seen which server and app they are linking.
import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { checkEnrollment, enroll, hubHost, type EnrollResult } from "../lib/enrollment";
import { HubRequestError } from "../lib/hub";
import { describeKeyStorage } from "../lib/keys";
import { useAccounts } from "../state/accounts";
import { Button, Card, Notice } from "../ui/components";
import { useTheme } from "../ui/theme";

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export default function Enroll() {
  const t = useTheme();
  const params = useLocalSearchParams<{ hub?: string; token?: string; app?: string }>();
  const check = checkEnrollment({ hub: first(params.hub), token: first(params.token), app: first(params.app) });
  const { addAccount, refresh } = useAccounts();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<EnrollResult | null>(null);

  if (!check.ok) {
    return (
      <View style={[styles.content, { backgroundColor: t.page }]}>
        <Notice tone="bad" title="This link can't be used">{check.reason}</Notice>
        <Button label="Scan again" kind="secondary" onPress={() => router.replace("/scan")} />
      </View>
    );
  }
  const { enrollment } = check;

  const link = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await enroll(enrollment);
      addAccount(result.account);
      setDone(result);
      void refresh(result.account.id);
    } catch (e) {
      setError(e instanceof HubRequestError ? e.message : "The phone could not be linked. Try again.");
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    const { account, pushProblem } = done;
    return (
      <ScrollView contentContainerStyle={[styles.content, { backgroundColor: t.page }]}>
        <Text style={[styles.title, { color: t.ink }]} accessibilityRole="header">
          Phone linked
        </Text>
        <Text style={[styles.body, { color: t.ink2 }]}>
          {account.appName} will now send codes for {account.userRef} to this phone.
          {account.totp ? " You can also use the offline code when you have no internet." : ""}
        </Text>
        <Text style={[styles.body, { color: t.ink2 }]}>Key stored in: {describeKeyStorage(account.key)}.</Text>
        {pushProblem ? <Notice tone="warning" title="Notifications are off">{pushProblem}</Notice> : null}
        <Button label="Done" onPress={() => router.replace("/")} />
      </ScrollView>
    );
  }

  return (
    <ScrollView contentContainerStyle={[styles.content, { backgroundColor: t.page }]}>
      <Text style={[styles.title, { color: t.ink }]} accessibilityRole="header">
        Link this phone{enrollment.appName ? ` to ${enrollment.appName}` : ""}?
      </Text>
      <Card>
        <Text style={[styles.label, { color: t.ink2 }]}>Server</Text>
        <Text style={[styles.value, { color: t.ink }]} selectable>
          {hubHost(enrollment.hub)}
        </Text>
        {enrollment.appName ? (
          <>
            <Text style={[styles.label, { color: t.ink2 }]}>App</Text>
            <Text style={[styles.value, { color: t.ink }]}>{enrollment.appName}</Text>
          </>
        ) : null}
      </Card>
      <Text style={[styles.body, { color: t.ink2 }]}>
        Only continue if you just asked to link your phone and this is your company&apos;s server. The phone creates
        a key that never leaves it; codes are then sent here.
      </Text>
      {error ? <Notice tone="bad" title="Not linked">{error}</Notice> : null}
      <Button label="Link this phone" busy={busy} onPress={() => void link()} />
      <Button label="Cancel" kind="secondary" disabled={busy} onPress={() => router.replace("/")} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { padding: 16, gap: 14, flexGrow: 1 },
  title: { fontSize: 24, fontWeight: "700" },
  body: { fontSize: 15, lineHeight: 22 },
  label: { fontSize: 13, fontWeight: "600", textTransform: "uppercase", letterSpacing: 0.6 },
  value: { fontSize: 17, fontWeight: "500", marginBottom: 4 },
});
