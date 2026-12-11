export type Role = "admin" | "viewer";
export type Purpose = "login" | "signup" | "password_reset" | "payment" | "gate_pass";
export type Channel = "push" | "email" | "sms" | "whatsapp" | "app";
export type RequestStatus =
  | "pending"
  | "sent"
  | "delivered"
  | "verified"
  | "failed"
  | "expired"
  | "locked"
  | "cancelled";

export interface Admin {
  id: string;
  email: string;
  name: string;
  role: Role;
  last_login_at: string | null;
}

export interface LoginChallenge {
  challenge: string;
  channel_used: string;
  expires_in: number;
  resend_after: number;
  totp_available: boolean;
}

export interface VerifyResult {
  valid: boolean;
  reason?: "verified" | "invalid" | "expired" | "locked";
  attempts_left?: number | null;
  retry_after?: number | null;
  admin?: Admin;
}

export interface Rule {
  ttl_seconds: number;
  max_attempts: number;
  resend_wait_seconds: number;
  max_per_hour: number;
}

export interface ClientApp {
  id: string;
  name: string;
  slug: string;
  api_key_prefix: string;
  previous_key_expires_at: string | null;
  allowed_channels: Channel[];
  allowed_purposes: Purpose[];
  totp_enabled: boolean;
  rate_limit_per_hour: number;
  status: "active" | "suspended";
  is_system: boolean;
  created_at: string;
  rules: Record<Purpose, { effective: Rule; default: Rule; custom: boolean }>;
}

export interface HubConfig {
  channels: Record<Channel, boolean>;
  providers: Record<string, string>;
  purposes: { id: Purpose; label: string }[];
  default_rules: Record<Purpose, Rule>;
  lockout_seconds: number;
  push_ack_timeout_seconds: number;
  limits: Record<string, number>;
  environment: string;
  public_base_url: string;
}

export interface Stats {
  window_hours: number;
  generated_at: string;
  previous: {
    requested: number;
    verified: number;
    failed: number;
    success: number | null;
    delivery_failure: number | null;
  };
  totals: Record<"requested" | RequestStatus, number>;
  rates: { success: number | null; delivery_failure: number | null; expired: number | null; push_ack: number | null };
  push: { planned: number; acknowledged: number; fell_back: number };
  failed_events: number;
  by_channel: { channel: string; requests: number; verified: number; success_rate: number | null }[];
  by_app: { app_id: string; name: string; requests: number; verified: number; success_rate: number | null }[];
  timeseries: { bucket: string; requested: number; verified: number; failed: number; partial: boolean }[];
  bucket: "hour" | "day";
  blocked_now: number;
  open_alerts: number;
}

export interface OtpRequestRow {
  id: string;
  app_id: string;
  app_name: string;
  user_ref: string;
  purpose: Purpose;
  channel_used: string | null;
  status: RequestStatus;
  created_at: string;
  expires_at: string;
  delivered_at: string | null;
  verified_at: string | null;
}

export interface OtpEventRow {
  event: string;
  channel: string | null;
  created_at: string;
  detail: Record<string, unknown>;
  ip?: string | null;
}

export interface OtpRequestDetail extends OtpRequestRow {
  user: { email: string | null; phone: string | null };
  events: OtpEventRow[];
}

export interface BlockedUser {
  app_id: string;
  app_name: string;
  purpose: Purpose;
  user_ref: string | null;
  locked_at: number | null;
  retry_after: number;
}

export interface DeviceRow {
  id: string;
  app_id: string;
  app_name: string;
  user_ref: string;
  platform: "android" | "ios";
  push_provider: string;
  has_push_token: boolean;
  name: string | null;
  totp: boolean;
  status: "active" | "revoked";
  last_seen_at: string | null;
  created_at: string;
  revoked_at: string | null;
}

export interface AlertRow {
  id: number;
  kind: "send_spike" | "failure_spike" | "lockout_spike" | string;
  app_id: string | null;
  message: string;
  data: Record<string, unknown> | null;
  created_at: string;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
}

export interface Enrollment {
  enrollment_token: string;
  enrollment_uri: string;
  expires_in: number;
}
