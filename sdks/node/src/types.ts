export type Purpose = "login" | "signup" | "password_reset" | "payment" | "gate_pass";
export type Channel = "push" | "email" | "sms" | "whatsapp" | "app";
export type VerifyReason = "verified" | "invalid" | "expired" | "locked";
export type RequestStatus = "pending" | "sent" | "delivered" | "verified" | "failed" | "expired" | "locked" | "cancelled";

export interface SendInput {
  /** Your app's own id for the user. */
  userRef: string;
  /** Email address or phone number (Indian numbers may omit +91). */
  destination: string;
  purpose: Purpose;
  /** Force one channel, e.g. when the user taps "Send another way". */
  channel?: Channel;
  /** The end user's IP, so per-IP limits apply to them rather than to your server. */
  clientIp?: string;
}

export interface SendResult {
  /** Keep this to verify. Not secret. */
  requestId: string;
  /** The first channel tried: "push", "email", "sms", "whatsapp" or "app". */
  channelUsed: string;
  /** Seconds until the code stops working. */
  expiresIn: number;
  /** Seconds before offering "Resend" or "Send another way". */
  resendAfter: number;
}

export type VerifyInput =
  | { code: string; requestId: string; userRef?: undefined; purpose?: undefined; clientIp?: string }
  | { code: string; requestId?: undefined; userRef: string; purpose: Purpose; clientIp?: string };

export interface VerifyTotpInput {
  userRef: string;
  purpose: Purpose;
  code: string;
  clientIp?: string;
}

export interface VerifyResult {
  /** The only thing to act on. Unknown users get the same "invalid" answer. */
  valid: boolean;
  reason: VerifyReason;
  requestId?: string;
  attemptsLeft?: number;
  /** Seconds until the user may try again, when reason is "locked". */
  retryAfter?: number;
}

export interface OtpEvent {
  event: string;
  channel: string | null;
  createdAt: Date;
  detail: Record<string, unknown>;
}

export interface OtpStatus {
  requestId: string;
  purpose: string;
  status: RequestStatus;
  channelUsed: string | null;
  createdAt: Date;
  expiresAt: Date;
  deliveredAt: Date | null;
  verifiedAt: Date | null;
  events: OtpEvent[];
}

export interface SendToAppInput {
  /** Your app's own id for the user who will see the code (e.g. the parent). */
  userRef: string;
  purpose: Purpose;
  /** Up to 300 characters shown with the code, e.g. what is being approved. */
  message?: string;
  clientIp?: string;
}

export interface InboxCode {
  requestId: string;
  /** Show only to the signed-in user it belongs to. */
  code: string;
  purpose: string;
  purposeLabel: string;
  message: string | null;
  appName: string;
  createdAt: Date;
  expiresAt: Date;
  /** Seconds left when the inbox was read. */
  expiresIn: number;
}

export interface Inbox {
  /** Live codes, newest first. */
  codes: InboxCode[];
  /** The hub's clock when it answered: count down from this, not the browser clock. */
  serverTime: Date;
}

export interface EnrollDeviceInput {
  userRef: string;
  destination?: string;
}

export interface Enrollment {
  /** Show this as a QR code for the MT Authenticator. Single use. */
  enrollmentUri: string;
  enrollmentToken: string;
  expiresIn: number;
}
