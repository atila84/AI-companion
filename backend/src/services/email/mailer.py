"""The mailer seam: a protocol, a console mailer for development and an SMTP mailer for real use."""

import asyncio
import logging
import smtplib
import ssl
import sys
from email.message import EmailMessage
from typing import Final, Protocol

from src.config import Settings

logger = logging.getLogger(__name__)


class EmailError(Exception):
    """Raised when an email could not be sent. Callers retry later; the cause is never echoed (it can contain addresses)."""


class Mailer(Protocol):
    """Sends one plain-text email."""

    async def send(self, to: str, subject: str, body: str) -> None:
        """Send `body` to `to`.

        Raises:
            EmailError: It could not be sent.
        """
        ...


class ConsoleMailer:
    """**Development only.** Writes the email to the log instead of sending it, so receipts can be seen without a mail server."""

    def __init__(self) -> None:
        """Keep what was 'sent' so tests (and a curious developer) can read it back."""
        self.sent: list[tuple[str, str, str]] = []

    async def send(self, to: str, subject: str, body: str) -> None:
        """'Send' by logging."""
        self.sent.append((to, subject, body))
        # Straight to stderr, not the logger: the app's loggers are not shown by default, and a development
        # mailer you cannot see is useless. This is the whole point of the console backend.
        print(f"\n=== EMAIL (console backend, NOT delivered) ===\nTo: {to}\nSubject: {subject}\n\n{body}\n=== end ===\n", file=sys.stderr, flush=True)


class SmtpMailer:
    """Sends through any SMTP server (SES, Postmark and Mailgun all offer SMTP)."""

    def __init__(self, settings: Settings, smtp_factory: type[smtplib.SMTP] = smtplib.SMTP) -> None:
        """Initialize the mailer.

        Args:
            settings: Host, port, credentials and the From address.
            smtp_factory: Injectable for tests.
        """
        self._s = settings
        self._smtp = smtp_factory

    def _deliver(self, message: EmailMessage) -> None:
        s = self._s
        with self._smtp(s.smtp_host, s.smtp_port, timeout=20) as server:  # type: ignore[arg-type]
            if s.smtp_starttls:
                server.starttls(context=ssl.create_default_context())
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password.get_secret_value() if s.smtp_password else "")
            server.send_message(message)

    async def send(self, to: str, subject: str, body: str) -> None:
        """Send over SMTP in a worker thread (smtplib is blocking)."""
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self._s.email_from, to, subject
        message.set_content(body)
        try:
            await asyncio.to_thread(self._deliver, message)
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailError(type(exc).__name__) from None


def build_mailer(settings: Settings) -> Mailer:
    """Choose the mailer named by `EMAIL_BACKEND`. `console` (the default) never delivers anything."""
    if settings.email_backend == "smtp":
        return SmtpMailer(settings)
    return ConsoleMailer()


#: A process-wide console mailer so every request shares one inbox in development.
_CONSOLE: Final[ConsoleMailer] = ConsoleMailer()


def shared_mailer(settings: Settings) -> Mailer:
    """The mailer the app uses: the shared console one in development, a fresh SMTP one otherwise."""
    return _CONSOLE if settings.email_backend == "console" else build_mailer(settings)
