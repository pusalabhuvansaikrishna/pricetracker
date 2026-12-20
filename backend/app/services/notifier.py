"""Gmail SMTP notifier. Credentials come only from environment-based settings."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

from app.config import Settings


class EmailNotConfiguredError(RuntimeError):
    pass


class EmailNotifier:
    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, subject: str, body: str, to: list[str], html: str | None = None) -> None:
        s = self.settings
        if not s.smtp_configured:
            raise EmailNotConfiguredError("SMTP_USERNAME, SMTP_PASSWORD and EMAIL_FROM must be set")
        if not to:
            raise EmailNotConfiguredError("No recipient: set alert emails on the product or EMAIL_TO")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = s.email_from
        msg["To"] = ", ".join(to)
        msg.set_content(body)
        if html:
            msg.add_alternative(html, subtype="html")  # clients that can't render HTML show the text part
        context = ssl.create_default_context()
        if s.smtp_port == 465:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=context) as smtp:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
                smtp.send_message(msg)
            return
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds) as smtp:
            smtp.ehlo()
            if s.smtp_use_starttls:
                smtp.starttls(context=context)
                smtp.ehlo()
            smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(msg)
