import * as Clipboard from "expo-clipboard";
import { useEffect, useState, type ReactNode } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, View, type ViewStyle } from "react-native";

import type { LiveCode } from "../lib/codes";
import { totp, totpRemaining, type TotpConfig } from "../lib/crypto";
import { hubNow } from "../lib/hub";
import { digits, useTheme } from "./theme";

export function Button({
  label,
  onPress,
  kind = "primary",
  busy = false,
  disabled = false,
  accessibilityHint,
}: {
  label: string;
  onPress: () => void;
  kind?: "primary" | "secondary" | "danger";
  busy?: boolean;
  disabled?: boolean;
  accessibilityHint?: string;
}) {
  const t = useTheme();
  const inactive = disabled || busy;
  const colors =
    kind === "primary"
      ? { bg: t.accent, fg: t.accentInk, border: t.accent }
      : kind === "danger"
        ? { bg: t.surface, fg: t.bad, border: t.bad }
        : { bg: t.surface, fg: t.ink, border: t.border };
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ disabled: inactive, busy }}
      accessibilityHint={accessibilityHint}
      disabled={inactive}
      onPress={onPress}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: colors.bg, borderColor: colors.border, opacity: inactive ? 0.55 : pressed ? 0.8 : 1 },
      ]}
    >
      {busy ? <ActivityIndicator color={colors.fg} /> : <Text style={[styles.buttonText, { color: colors.fg }]}>{label}</Text>}
    </Pressable>
  );
}

export function Card({ children, style }: { children: ReactNode; style?: ViewStyle }) {
  const t = useTheme();
  return <View style={[styles.card, { backgroundColor: t.surface, borderColor: t.border }, style]}>{children}</View>;
}

export function Notice({ tone, title, children }: { tone: "info" | "warning" | "bad"; title: string; children?: ReactNode }) {
  const t = useTheme();
  const palette =
    tone === "bad"
      ? { bg: t.badWash, fg: t.bad, icon: "!" }
      : tone === "warning"
        ? { bg: t.warningWash, fg: t.warning, icon: "!" }
        : { bg: t.wash, fg: t.ink2, icon: "i" };
  return (
    <View style={[styles.notice, { backgroundColor: palette.bg }]} accessibilityRole={tone === "info" ? undefined : "alert"}>
      <View style={[styles.noticeIcon, { borderColor: palette.fg }]} importantForAccessibility="no-hide-descendants">
        <Text style={[styles.noticeIconText, { color: palette.fg }]}>{palette.icon}</Text>
      </View>
      <View style={{ flex: 1 }}>
        <Text style={[styles.noticeTitle, { color: palette.fg }]}>{title}</Text>
        {typeof children === "string" ? <Text style={[styles.noticeBody, { color: t.ink }]}>{children}</Text> : children}
      </View>
    </View>
  );
}

/** "123 456" for display; screen readers get "1 2 3 4 5 6". */
function spaced(code: string): { shown: string; spoken: string } {
  const half = Math.ceil(code.length / 2);
  return { shown: `${code.slice(0, half)} ${code.slice(half)}`, spoken: code.split("").join(" ") };
}

function formatRemaining(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function spokenRemaining(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  const m = Math.floor(s / 60);
  return m > 0 ? `${m} minute${m === 1 ? "" : "s"} ${s % 60} seconds` : `${s} seconds`;
}

function useCopy(): [string | null, (value: string, expiresAt?: Date) => Promise<void>] {
  const [copied, setCopied] = useState<string | null>(null);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(null), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  const copy = async (value: string, expiresAt?: Date) => {
    // Codes are secrets: hide them from Android's clipboard preview and keep them off other Apple devices.
    await Clipboard.setStringAsync(value, { android: { isSensitive: true }, ios: { localOnly: true, expiresAt } });
    setCopied(value);
  };
  return [copied, copy];
}

function Countdown({ remaining, total, urgentBelow }: { remaining: number; total: number; urgentBelow: number }) {
  const t = useTheme();
  const fraction = Math.max(0, Math.min(1, remaining / total));
  const urgent = remaining <= urgentBelow;
  return (
    <View style={[styles.track, { backgroundColor: t.track }]} importantForAccessibility="no-hide-descendants">
      <View style={[styles.fill, { width: `${fraction * 100}%`, backgroundColor: urgent ? t.urgent : t.accent }]} />
    </View>
  );
}

/** A code pushed by the hub: which app asked, why, the code and how long it is valid. */
export function CodeCard({ code, now, onDone }: { code: LiveCode; now: number; onDone: () => void }) {
  const t = useTheme();
  const [copied, copy] = useCopy();
  const remaining = code.expiresAt - hubNow(code.hub, now);
  const { shown, spoken } = spaced(code.code);
  // The bar runs from when the code reached this phone to its expiry.
  const [initialTotal] = useState(() => Math.max(code.expiresAt - hubNow(code.hub, now), 30));
  return (
    <Card>
      <View
        accessible
        accessibilityLabel={`${code.purposeLabel} code for ${code.appName}: ${spoken}. Expires in ${spokenRemaining(remaining)}.`}
      >
        <Text style={[styles.eyebrow, { color: t.ink2 }]}>{code.appName}</Text>
        <Text style={[styles.cardTitle, { color: t.ink }]}>{code.purposeLabel}</Text>
        <Text style={[styles.code, digits, { color: t.ink }]} selectable>
          {shown}
        </Text>
        <View style={styles.row}>
          <Text style={[styles.meta, digits, { color: remaining <= 30 ? t.urgent : t.ink2 }]}>
            Expires in {formatRemaining(remaining)}
          </Text>
        </View>
        <Countdown remaining={remaining} total={initialTotal} urgentBelow={30} />
      </View>
      <View style={styles.actions}>
        <View style={{ flex: 1 }}>
          <Button
            label={copied === code.code ? "Copied" : "Copy code"}
            onPress={() => void copy(code.code, new Date(Date.now() + Math.max(remaining, 0) * 1000))}
          />
        </View>
        <View style={{ flex: 1 }}>
          <Button label="Done" kind="secondary" onPress={onDone} accessibilityHint="Hides this code" />
        </View>
      </View>
      <Text style={[styles.fine, { color: t.ink2 }]}>
        Only type this code into {code.appName}. Nobody from the company will ask you for it.
      </Text>
    </Card>
  );
}

/** Offline code from the TOTP secret the hub sealed for this phone (works without internet). */
export function TotpLine({ config, now, label }: { config: TotpConfig; now: number; label: string }) {
  const t = useTheme();
  const [copied, copy] = useCopy();
  const seconds = now / 1000;
  const value = totp(config, seconds);
  const remaining = totpRemaining(config, seconds);
  const { shown, spoken } = spaced(value);
  return (
    <View style={[styles.totp, { borderTopColor: t.border }]}>
      <View
        style={{ flex: 1 }}
        accessible
        accessibilityLabel={`Offline code for ${label}: ${spoken}. Changes in ${remaining} seconds.`}
      >
        <Text style={[styles.meta, { color: t.ink2 }]}>Offline code</Text>
        <Text style={[styles.totpCode, digits, { color: t.ink }]}>{shown}</Text>
        <Countdown remaining={remaining} total={config.period} urgentBelow={5} />
        <Text style={[styles.meta, digits, { color: t.ink2 }]}>New code in {remaining}s</Text>
      </View>
      <View style={{ width: 112 }}>
        <Button
          label={copied === value ? "Copied" : "Copy"}
          kind="secondary"
          onPress={() => void copy(value, new Date(Date.now() + remaining * 1000))}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  button: {
    minHeight: 48,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 16,
    alignItems: "center",
    justifyContent: "center",
  },
  buttonText: { fontSize: 16, fontWeight: "600" },
  card: { borderRadius: 14, borderWidth: StyleSheet.hairlineWidth, padding: 16, gap: 12 },
  notice: { flexDirection: "row", gap: 12, borderRadius: 12, padding: 14 },
  noticeIcon: {
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 2,
    alignItems: "center",
    justifyContent: "center",
    marginTop: 1,
  },
  noticeIconText: { fontSize: 13, fontWeight: "800", lineHeight: 16 },
  noticeTitle: { fontSize: 15, fontWeight: "700" },
  noticeBody: { fontSize: 15, lineHeight: 21, marginTop: 2 },
  eyebrow: { fontSize: 13, fontWeight: "600", textTransform: "uppercase", letterSpacing: 0.6 },
  cardTitle: { fontSize: 18, fontWeight: "600", marginTop: 2 },
  code: { fontSize: 44, fontWeight: "700", letterSpacing: 4, marginTop: 8 },
  row: { flexDirection: "row", justifyContent: "space-between", marginBottom: 6 },
  meta: { fontSize: 14 },
  track: { height: 4, borderRadius: 2, overflow: "hidden" },
  fill: { height: 4, borderRadius: 2 },
  actions: { flexDirection: "row", gap: 10 },
  fine: { fontSize: 13, lineHeight: 18 },
  totp: { flexDirection: "row", alignItems: "center", gap: 16, borderTopWidth: StyleSheet.hairlineWidth, paddingTop: 12 },
  totpCode: { fontSize: 30, fontWeight: "700", letterSpacing: 3, marginVertical: 4 },
});
