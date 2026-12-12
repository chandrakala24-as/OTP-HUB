"""Email adapter: real SMTP delivery through Django's mail system (Gmail, SES, SendGrid, ...)."""

from __future__ import annotations

import smtplib
from email.utils import make_msgid, parseaddr

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

from . import templates
from .base import ChannelAdapter, DeliveryError, DeliveryResult, OutboundMessage


class SmtpEmailAdapter(ChannelAdapter):
    channel = "email"
    provider = "smtp"

    def __init__(self) -> None:
        _, from_addr = parseaddr(settings.EMAIL_FROM)
        self._domain = from_addr.split("@", 1)[1] if "@" in from_addr else "localhost"

    def _build(self, to: str, subject: str, text: str, html: str | None, request_id: str | None) -> EmailMultiAlternatives:
        headers = {"Message-ID": make_msgid(domain=self._domain), "Auto-Submitted": "auto-generated"}
        if request_id:
            # Lets SES/SNS bounce and delivery notifications be matched back to the request.
            headers["X-MT-OTP-Request"] = request_id
        reply_to = [settings.EMAIL_REPLY_TO] if getattr(settings, "EMAIL_REPLY_TO", None) else None
        msg = EmailMultiAlternatives(
            subject=subject, body=text, from_email=settings.EMAIL_FROM, to=[to], headers=headers, reply_to=reply_to
        )
        if html:
            msg.attach_alternative(html, "text/html")
        return msg

    def _send(self, msg: EmailMultiAlternatives) -> None:
        try:
            with get_connection(fail_silently=False) as connection:
                sent = connection.send_messages([msg])
        except smtplib.SMTPRecipientsRefused as exc:
            raise DeliveryError("email address was refused", permanent=True, invalid_target=True) from exc
        except smtplib.SMTPAuthenticationError as exc:
            # Wrong SMTP_USERNAME / SMTP_PASSWORD (Gmail needs an App Password). Every email fails
            # until it is fixed, so say so plainly; the code itself is never in the error.
            raise DeliveryError(f"SMTP login refused by {settings.EMAIL_HOST} (check SMTP_USERNAME/SMTP_PASSWORD)") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise DeliveryError(f"SMTP error: {type(exc).__name__}") from exc
        if not sent:
            raise DeliveryError("the mail server did not accept the email")

    def deliver(self, message: OutboundMessage) -> DeliveryResult:
        msg = self._build(
            message.to,
            templates.email_subject(message),
            templates.email_text(message),
            templates.email_html(message),
            message.request_id,
        )
        self._send(msg)
        return DeliveryResult(provider=self.provider, provider_ref=msg.extra_headers["Message-ID"])

    def send_notice(self, to: str, subject: str, text: str) -> None:
        """Plain operational email (alerts). Never used for codes."""
        self._send(self._build(to, subject, text, None, None))


def build_email_adapter() -> SmtpEmailAdapter | None:
    return SmtpEmailAdapter() if getattr(settings, "EMAIL_CONFIGURED", settings.EMAIL_ENABLED) else None
