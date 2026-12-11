# mt-otp-hub (Python)

Client for the MT OTP Hub. Send a one-time code to a user and check what they typed, from any
Python app. Python 3.10+, one dependency (`httpx`).

```bash
pip install ./sdks/python
```

```python
from mt_otp_hub import OtpHub, RateLimitedError

hub = OtpHub("https://otp.example.com", api_key="mtk_...")  # or set MT_OTP_HUB_URL / MT_OTP_HUB_API_KEY

# 1. Send. Goes to the user's MT Authenticator if they linked one, otherwise to the destination.
try:
    sent = hub.send("emp-1042", "priya@example.com", "login", client_ip=request_ip)
except RateLimitedError as e:
    show(f"Please wait {e.retry_after} seconds")  # e.code: resend_cooldown, rate_limited or locked

# 2. Verify what the user typed.
result = hub.verify(code_from_user, request_id=sent.request_id, client_ip=request_ip)
if result:                     # result.valid
    sign_in()
elif result.locked:            # too many wrong codes: wait result.retry_after seconds
    ...
else:                          # "invalid" or "expired"; result.attempts_left
    ...

# "Send another way" after sent.resend_after seconds:
hub.send("emp-1042", "+919876543210", "login", channel="sms")

# Offline codes from the MT Authenticator (app must have offline codes enabled):
hub.verify_totp("emp-1042", "login", code_from_user)

# Link a user's MT Authenticator: show enrollment.enrollment_uri as a QR code.
enrollment = hub.enroll_device("emp-1042")

# Where is a code? queued, sent, delivered, verified, failed, expired, locked or replaced.
hub.status(sent.request_id).status

# Show the code in your own app's OTP section instead (app needs the "app" channel enabled).
sent = hub.send_to_app("parent-77", "gate_pass", message="Gate pass for Ravi, out 12 Dec 5 PM")
for item in hub.inbox("parent-77"):   # server-side, only for the signed-in user
    show(item.code, item.message, item.expires_in)
hub.verify(code_the_warden_typed, request_id=sent.request_id)
```

`AsyncOtpHub` has the same methods as coroutines (`async with AsyncOtpHub(...) as hub:`).

**Purposes:** `login`, `signup`, `password_reset`, `payment`, `gate_pass`. **Channels:** `push`, `email`, `sms`,
`whatsapp`, `app` (the app inbox: used only by `send_to_app`, read with `inbox`).

Anyone with the API key can read the app inbox, so a code sent with `send_to_app` proves only that
the person was signed in to your app as that user. `repr()` of an inbox entry leaves the code out.

**Errors** all subclass `OtpHubError` and carry `status`, `code`, `message`, `retry_after` and
`fields`: `AuthenticationError` (401), `PermissionDeniedError` (403), `NotFoundError` (404),
`ConflictError` (409), `InvalidRequestError` (400/422), `RateLimitedError` (429) and
`ServiceUnavailableError` (5xx or unreachable).

`send` and `verify` are never retried automatically: a retried send would hit the resend
cooldown, and a retried verify would count as another attempt. The API key is never printed
(`repr(hub)` shows only its prefix). Keep it server-side.
