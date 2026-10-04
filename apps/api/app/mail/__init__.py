"""Outgoing email (invitations, password resets, budget alerts).

Email is optional. With SMTP settings the platform sends real mail; without
them development logs each message (links included) and other environments
send nothing, so features that need email say so in the API and dashboard.
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from typing import Protocol

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger(__name__)
SMTP_TIMEOUT_SECONDS = 15


class MailError(Exception):
    """Raised when a message could not be handed to the mail server."""


@dataclass(frozen=True, slots=True)
class Mail:
    to: str
    subject: str
    text: str
    html: str | None = None


class Mailer(Protocol):
    @property
    def configured(self) -> bool:
        """True when messages actually reach people (not only the log)."""
        ...

    async def send(self, mail: Mail) -> None: ...


class SmtpMailer:
    configured = True

    def __init__(self, settings: Settings) -> None:
        self.host = settings.smtp_host or "localhost"
        self.port = settings.smtp_port
        self.security = settings.smtp_security
        self.username = settings.smtp_username
        self.password = (
            settings.smtp_password.get_secret_value() if settings.smtp_password else None
        )
        self.sender = settings.smtp_from

    def _message(self, mail: Mail) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = mail.to
        message["Subject"] = mail.subject
        domain = parseaddr(self.sender)[1].rpartition("@")[2] or None
        message["Message-ID"] = make_msgid(domain=domain)
        message.set_content(mail.text)
        if mail.html:
            message.add_alternative(mail.html, subtype="html")
        return message

    def _send_blocking(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if self.security == "ssl":
            smtp = smtplib.SMTP_SSL(
                self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS, context=context
            )
        else:
            smtp = smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS)
        with smtp:
            if self.security == "starttls":
                smtp.starttls(context=context)
            if self.username:
                smtp.login(self.username, self.password or "")
            smtp.send_message(message)

    async def send(self, mail: Mail) -> None:
        try:
            await asyncio.to_thread(self._send_blocking, self._message(mail))
        except (OSError, smtplib.SMTPException) as exc:
            log.warning("mail_failed", to_domain=mail.to.rpartition("@")[2], error=str(exc))
            raise MailError(f"The mail server refused the message: {exc}") from exc
        log.info("mail_sent", to_domain=mail.to.rpartition("@")[2], subject=mail.subject)


class LogMailer:
    """Development fallback: the message (with its links) goes to the log."""

    configured = False

    async def send(self, mail: Mail) -> None:
        log.info("mail_not_sent_no_smtp", to=mail.to, subject=mail.subject, body=mail.text)


class NullMailer:
    """No SMTP outside development: nothing is sent and nothing sensitive is logged."""

    configured = False

    async def send(self, mail: Mail) -> None:
        log.info("mail_not_sent_no_smtp", to_domain=mail.to.rpartition("@")[2])


def create_mailer(settings: Settings) -> Mailer:
    if settings.smtp_host:
        return SmtpMailer(settings)
    return LogMailer() if settings.env == "development" else NullMailer()
