"""Message text for each channel. Codes appear only in the message sent to the user."""

from __future__ import annotations

import html

from .base import OutboundMessage

PUSH_TITLE = "MT Authenticator"


def push_body(msg: OutboundMessage) -> str:
    # Shown on the lock screen, so it never contains the code.
    return f"You have a new code for {msg.app_name} {msg.purpose_label}."


def email_subject(msg: OutboundMessage) -> str:
    return f"Your {msg.app_name} {msg.purpose_label} code"


def email_text(msg: OutboundMessage) -> str:
    return (
        f"Your {msg.app_name} {msg.purpose_label} code is:\n\n"
        f"    {msg.code}\n\n"
        f"It expires in {msg.minutes} minute{'s' if msg.minutes != 1 else ''} and works once.\n"
        "Never share this code. Manchester Technologies staff will never ask for it.\n\n"
        "If you didn't ask for this code, you can ignore this email.\n"
    )


def email_html(msg: OutboundMessage) -> str:
    app = html.escape(msg.app_name)
    label = html.escape(msg.purpose_label)
    code = html.escape(msg.code or "")
    plural = "s" if msg.minutes != 1 else ""
    return f"""<!doctype html>
<html><body style="margin:0;padding:24px;background:#f4f5f7;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#1d2433">
  <table role="presentation" width="100%" style="max-width:480px;margin:0 auto;background:#ffffff;border-radius:12px;padding:32px">
    <tr><td>
      <p style="margin:0 0 8px;font-size:14px;color:#5b6475">Manchester Technologies</p>
      <h1 style="margin:0 0 24px;font-size:20px;font-weight:600">Your {app} {label} code</h1>
      <p style="margin:0 0 24px;font-size:36px;letter-spacing:8px;font-weight:700;font-family:Consolas,Menlo,monospace">{code}</p>
      <p style="margin:0 0 8px;font-size:14px">It expires in {msg.minutes} minute{plural} and works once.</p>
      <p style="margin:0 0 24px;font-size:14px">Never share this code. Our staff will never ask for it.</p>
      <p style="margin:0;font-size:12px;color:#5b6475">If you didn't ask for this code, you can ignore this email.</p>
    </td></tr>
  </table>
</body></html>"""


def sms_text(template: str, msg: OutboundMessage) -> str:
    return template.format(code=msg.code, app=msg.app_name, purpose=msg.purpose_label, minutes=msg.minutes)
