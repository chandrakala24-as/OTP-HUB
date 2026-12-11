/** Errors thrown by the client. Each carries the hub's error `code` and the HTTP `status`. */

export interface FieldProblem {
  field: string;
  problem: string;
}

export interface OtpHubErrorDetails {
  status?: number;
  code?: string;
  retryAfter?: number;
  fields?: FieldProblem[];
  body?: unknown;
  cause?: unknown;
}

export class OtpHubError extends Error {
  /** HTTP status, when the hub answered. */
  readonly status: number | undefined;
  /** The hub's machine-readable code, e.g. "resend_cooldown", "invalid_api_key". */
  readonly code: string;
  /** Seconds to wait before trying again (rate limits, cooldowns, lockouts). */
  readonly retryAfter: number | undefined;
  /** Which fields were rejected (never their values). */
  readonly fields: FieldProblem[];
  readonly body: unknown;

  constructor(message: string, details: OtpHubErrorDetails = {}) {
    super(message, details.cause !== undefined ? { cause: details.cause } : undefined);
    this.name = new.target.name;
    this.status = details.status;
    this.code = details.code ?? "error";
    this.retryAfter = details.retryAfter;
    this.fields = details.fields ?? [];
    this.body = details.body;
  }
}

/** 401: missing or wrong API key. */
export class AuthenticationError extends OtpHubError {}
/** 403: the app is suspended, or this channel/purpose isn't allowed for it. */
export class PermissionDeniedError extends OtpHubError {}
/** 404: no such request for this app. */
export class NotFoundError extends OtpHubError {}
/** 409: e.g. the user already has the maximum number of linked phones. */
export class ConflictError extends OtpHubError {}
/** 400/422: rejected input, e.g. a bad destination, or no linked phone for push. */
export class InvalidRequestError extends OtpHubError {}
/** 429: "rate_limited", "resend_cooldown" or "locked". Wait `retryAfter` seconds. */
export class RateLimitedError extends OtpHubError {}
/** 5xx, or the hub could not be reached. */
export class ServiceUnavailableError extends OtpHubError {}

const BY_STATUS: Record<number, typeof OtpHubError> = {
  400: InvalidRequestError,
  401: AuthenticationError,
  403: PermissionDeniedError,
  404: NotFoundError,
  409: ConflictError,
  422: InvalidRequestError,
  429: RateLimitedError,
};

export function errorFromResponse(status: number, body: unknown, retryAfterHeader: string | null): OtpHubError {
  const err = (body as { error?: { code?: string; message?: string; retry_after?: number; fields?: FieldProblem[] } } | null)?.error ?? {};
  let retryAfter = err.retry_after ?? undefined;
  if (retryAfter === undefined && retryAfterHeader && /^\d+$/.test(retryAfterHeader)) retryAfter = Number(retryAfterHeader);
  const Cls = BY_STATUS[status] ?? (status >= 500 ? ServiceUnavailableError : OtpHubError);
  return new Cls(err.message ?? `The hub answered ${status}`, { status, code: err.code ?? "error", retryAfter, fields: err.fields, body });
}
