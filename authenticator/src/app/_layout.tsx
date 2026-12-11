import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useColorScheme } from "react-native";

import { AccountsProvider } from "../state/accounts";
import { useTheme } from "../ui/theme";

export default function RootLayout() {
  const t = useTheme();
  const scheme = useColorScheme();
  return (
    <AccountsProvider>
      <StatusBar style={scheme === "dark" ? "light" : "dark"} />
      <Stack
        screenOptions={{
          headerStyle: { backgroundColor: t.surface },
          headerTintColor: t.accent,
          headerTitleStyle: { color: t.ink },
          contentStyle: { backgroundColor: t.page },
        }}
      >
        <Stack.Screen name="index" options={{ title: "MT Authenticator" }} />
        <Stack.Screen name="scan" options={{ title: "Link a company app", presentation: "modal" }} />
        <Stack.Screen name="enroll" options={{ title: "Link this phone", presentation: "modal" }} />
        <Stack.Screen name="account/[id]" options={{ title: "Account" }} />
      </Stack>
    </AccountsProvider>
  );
}
