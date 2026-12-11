import type { Purpose } from "./types";

const full = new Intl.NumberFormat("en-GB");
const compact = new Intl.NumberFormat("en-GB", { notation: "compact", maximumFractionDigits: 1 });

/** Stat-tile values: full under 10,000, compact above (12.9K). */
export function count(n: number): string {
  return Math.abs(n) < 10_000 ? full.format(n) : compact.format(n);
}

export function fullCount(n: number): string {
  return full.format(n);
}

export function percent(rate: number | null | undefined, digits = 0): string {
  if (rate === null || rate === undefined) return "–";
  return `${(rate * 100).toFixed(digits)}%`;
}

/** Axis ticks: in full under 10,000, compact on an axis that reaches it. */
export function axisTick(n: number, max: number): string {
  return max >= 10_000 ? compact.format(n) : full.format(n);
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  return d.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function shortDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function hourLabel(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

export function bucketLabel(iso: string, unit: "hour" | "day"): string {
  if (unit === "day") return new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  return new Date(iso).toLocaleString("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" });
}

export function relative(iso: string | null | undefined): string {
  if (!iso) return "never";
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return s ? `${m} min ${s} s` : `${m} min`;
}

export const PURPOSE_LABELS: Record<Purpose, string> = {
  login: "Login",
  signup: "Sign-up / email check",
  password_reset: "Password reset",
  payment: "Payment or sensitive action",
  gate_pass: "Gate pass approval",
};

export const CHANNEL_LABELS: Record<string, string> = {
  push: "MT Authenticator",
  email: "Email",
  sms: "SMS",
  whatsapp: "WhatsApp",
  app: "App inbox",
  totp: "Offline code",
  none: "None",
};
