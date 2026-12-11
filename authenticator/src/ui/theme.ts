import { useColorScheme } from "react-native";

// Same tokens as the admin dashboard (dashboard/src/theme.css), so the two read as one product.
const light = {
  page: "#f9f9f9",
  surface: "#ffffff",
  wash: "rgba(11, 11, 11, 0.04)",
  ink: "#191919",
  ink2: "#666666",
  border: "rgba(11, 11, 11, 0.1)",
  track: "#cce3fd",
  accent: "#1b64be",
  accentInk: "#ffffff",
  good: "#006c10",
  warning: "#8a5a00",
  warningWash: "#fff4d6",
  bad: "#b42318",
  badWash: "#fdeceb",
  urgent: "#dc3c3d",
};

const dark: typeof light = {
  page: "#0b0b0b",
  surface: "#191919",
  wash: "rgba(255, 255, 255, 0.05)",
  ink: "#efefef",
  ink2: "#9c9c9c",
  border: "rgba(255, 255, 255, 0.1)",
  track: "#0e3d7e",
  accent: "#5aa2f0",
  accentInk: "#0b0b0b",
  good: "#53c556",
  warning: "#f5c451",
  warningWash: "#2e2510",
  bad: "#ff8a80",
  badWash: "#2f1514",
  urgent: "#ff6b6b",
};

export type Theme = typeof light;

export function useTheme(): Theme {
  return useColorScheme() === "dark" ? dark : light;
}

/** Digits that do not shift as they change (codes, countdowns). */
export const digits = { fontVariant: ["tabular-nums" as const] };
