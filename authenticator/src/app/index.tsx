import { Link, router, Stack } from "expo-router";
import { ActivityIndicator, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from "react-native";

import { hubHost } from "../lib/enrollment";
import type { Account } from "../lib/storage";
import { useAccounts, useTick } from "../state/accounts";
import { Button, Card, CodeCard, Notice, TotpLine } from "../ui/components";
import { useTheme } from "../ui/theme";

function AccountCard({ account, now, problem }: { account: Account; now: number; problem?: string }) {
  const t = useTheme();
  return (
    <Card>
      <Link href={{ pathname: "/account/[id]", params: { id: account.id } }} asChild>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={`${account.appName}, signed in as ${account.userRef}`}
          accessibilityHint="Shows account details and lets you remove this phone"
          style={({ pressed }) => [styles.accountHead, pressed && { opacity: 0.7 }]}
        >
          <View style={{ flex: 1 }}>
            <Text style={[styles.accountName, { color: t.ink }]}>{account.appName}</Text>
            <Text style={[styles.accountMeta, { color: t.ink2 }]} numberOfLines={1}>
              {account.userRef} · {hubHost(account.hub)}
            </Text>
          </View>
          <Text style={[styles.chevron, { color: t.ink2 }]} importantForAccessibility="no">
            ›
          </Text>
        </Pressable>
      </Link>
      {account.removedByHub ? (
        <Notice tone="warning" title="This phone was removed">
          {`${account.appName} no longer sends codes here. Open the account to remove it from this phone.`}
        </Notice>
      ) : null}
      {problem ? <Notice tone="bad" title="Couldn't check for codes">{problem}</Notice> : null}
      {account.totp && !account.removedByHub ? (
        <TotpLine config={account.totp} now={now} label={account.appName} />
      ) : null}
    </Card>
  );
}

export default function Home() {
  const t = useTheme();
  const now = useTick();
  const { ready, accounts, codes, refreshing, problems, refresh, dismissCode } = useAccounts();

  if (!ready) {
    return (
      <View style={[styles.center, { backgroundColor: t.page }]}>
        <ActivityIndicator color={t.accent} />
      </View>
    );
  }

  const sorted = [...codes].sort((a, b) => b.expiresAt - a.expiresAt);
  return (
    <>
      <Stack.Screen
        options={{
          headerRight: () =>
            accounts.length > 0 ? (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Link another company app"
                hitSlop={12}
                onPress={() => router.push("/scan")}
              >
                <Text style={[styles.headerAction, { color: t.accent }]}>Add</Text>
              </Pressable>
            ) : null,
        }}
      />
      <ScrollView
        contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => void refresh()} tintColor={t.accent} />}
      >
        {accounts.length === 0 ? (
          <View style={styles.empty}>
            <Text style={[styles.emptyTitle, { color: t.ink }]} accessibilityRole="header">
              Get sign-in codes on this phone
            </Text>
            <Text style={[styles.emptyBody, { color: t.ink2 }]}>
              Open a company app on your computer, choose to link the MT Authenticator, and scan the QR code it shows.
              Codes then arrive here instead of by email or SMS.
            </Text>
            <Button label="Scan a link code" onPress={() => router.push("/scan")} />
          </View>
        ) : (
          <>
            <Text style={[styles.section, { color: t.ink2 }]} accessibilityRole="header">
              Codes
            </Text>
            {sorted.length === 0 ? (
              <Text style={[styles.waiting, { color: t.ink2 }]}>
                No codes waiting. When a company app sends you a code it appears here. Pull down to check now.
              </Text>
            ) : (
              sorted.map((code) => (
                <CodeCard key={code.requestId} code={code} now={now} onDone={() => dismissCode(code.requestId)} />
              ))
            )}
            <Text style={[styles.section, { color: t.ink2 }]} accessibilityRole="header">
              Accounts
            </Text>
            {accounts.map((account) => (
              <AccountCard key={account.id} account={account} now={now} problem={problems[account.id]} />
            ))}
          </>
        )}
      </ScrollView>
    </>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  content: { padding: 16, gap: 12, paddingBottom: 48 },
  headerAction: { fontSize: 17, fontWeight: "600" },
  empty: { gap: 16, paddingTop: 32 },
  emptyTitle: { fontSize: 24, fontWeight: "700" },
  emptyBody: { fontSize: 16, lineHeight: 23 },
  section: { fontSize: 13, fontWeight: "700", textTransform: "uppercase", letterSpacing: 0.6, marginTop: 8 },
  waiting: { fontSize: 15, lineHeight: 21 },
  accountHead: { flexDirection: "row", alignItems: "center", minHeight: 44 },
  accountName: { fontSize: 18, fontWeight: "600" },
  accountMeta: { fontSize: 14, marginTop: 2 },
  chevron: { fontSize: 28, paddingLeft: 8 },
});
