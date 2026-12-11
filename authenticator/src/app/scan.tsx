import { CameraView, useCameraPermissions, type BarcodeScanningResult } from "expo-camera";
import { router } from "expo-router";
import { useRef, useState } from "react";
import { Linking, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";

import { parseEnrollmentUri } from "../lib/enrollment";
import { Button, Notice } from "../ui/components";
import { useTheme } from "../ui/theme";

export default function Scan() {
  const t = useTheme();
  const [permission, requestPermission] = useCameraPermissions();
  const [problem, setProblem] = useState<string | null>(null);
  const [pasted, setPasted] = useState("");
  const handled = useRef(false);

  const accept = (text: string) => {
    const result = parseEnrollmentUri(text);
    if (!result.ok) {
      setProblem(result.reason);
      return false;
    }
    handled.current = true;
    const { hub, token, appName } = result.enrollment;
    router.replace({ pathname: "/enroll", params: { hub, token, app: appName ?? "" } });
    return true;
  };

  const onScanned = ({ data }: BarcodeScanningResult) => {
    if (handled.current) return;
    if (!accept(data)) {
      // Pause briefly so a wrong code does not re-trigger many times a second.
      handled.current = true;
      setTimeout(() => {
        handled.current = false;
      }, 2000);
    }
  };

  return (
    <ScrollView contentContainerStyle={[styles.content, { backgroundColor: t.page }]} keyboardShouldPersistTaps="handled">
      <Text style={[styles.lead, { color: t.ink }]}>
        Scan the QR code that the company app shows when you choose to link the MT Authenticator.
      </Text>

      {!permission ? null : permission.granted ? (
        <View style={styles.cameraFrame}>
          <CameraView
            style={StyleSheet.absoluteFill}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: ["qr"] }}
            onBarcodeScanned={onScanned}
            accessibilityLabel="Camera view for scanning the link QR code"
          />
        </View>
      ) : (
        <Notice tone="info" title="Camera access is needed to scan">
          <View style={{ gap: 10, marginTop: 8 }}>
            <Text style={{ color: t.ink, fontSize: 15, lineHeight: 21 }}>
              The camera is only used to read the link code. You can also paste the link below.
            </Text>
            {permission.canAskAgain ? (
              <Button label="Allow camera" onPress={() => void requestPermission()} />
            ) : (
              <Button label="Open Settings" kind="secondary" onPress={() => void Linking.openSettings()} />
            )}
          </View>
        </Notice>
      )}

      {problem ? <Notice tone="bad" title="That code can't be used">{problem}</Notice> : null}

      <Text style={[styles.label, { color: t.ink }]} nativeID="paste-label">
        Or paste the link
      </Text>
      <TextInput
        accessibilityLabelledBy="paste-label"
        value={pasted}
        onChangeText={setPasted}
        placeholder="mtauth://enroll?..."
        placeholderTextColor={t.ink2}
        autoCapitalize="none"
        autoCorrect={false}
        style={[styles.input, { color: t.ink, borderColor: t.border, backgroundColor: t.surface }]}
        onSubmitEditing={() => accept(pasted)}
        returnKeyType="go"
      />
      <Button label="Continue" kind="secondary" disabled={!pasted.trim()} onPress={() => accept(pasted)} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { padding: 16, gap: 14, flexGrow: 1 },
  lead: { fontSize: 16, lineHeight: 23 },
  cameraFrame: { aspectRatio: 1, borderRadius: 16, overflow: "hidden", backgroundColor: "#000" },
  label: { fontSize: 15, fontWeight: "600", marginTop: 8 },
  input: { minHeight: 48, borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, fontSize: 15 },
});
