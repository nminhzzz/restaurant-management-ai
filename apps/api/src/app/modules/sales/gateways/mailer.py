"""Mail the issued e-invoice PDF to the buyer (handoff 2026-11-29).

Plain SMTP: Gmail with an App Password for the demo. A real e-invoice provider usually
mails the buyer itself; its connector would then make this step unnecessary.

Neither the password nor the recipient address is logged here.
"""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

from app.core.config import get_settings


class MailError(Exception):
    """The mail was not handed to the SMTP server; the message is shown to the cashier."""


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    body: str
    sender_name: str
    filename: str
    pdf: bytes


class Mailer(Protocol):
    async def send(self, mail: Mail) -> None: ...


class SmtpMailer:
    async def send(self, mail: Mail) -> None:
        settings = get_settings()
        sender = settings.smtp_from or settings.smtp_username
        if not settings.smtp_host or not sender:
            raise MailError("Chưa cấu hình gửi email (SMTP_HOST, SMTP_USERNAME).")
        message = EmailMessage()
        message["Subject"] = mail.subject
        message["From"] = formataddr((mail.sender_name, sender))
        message["To"] = mail.to
        message.set_content(mail.body)
        message.add_attachment(
            mail.pdf, maintype="application", subtype="pdf", filename=mail.filename
        )
        try:
            await asyncio.to_thread(self._deliver, message)
        except smtplib.SMTPAuthenticationError as exc:
            raise MailError(
                "Máy chủ email từ chối đăng nhập; kiểm tra tài khoản và App Password."
            ) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            raise MailError("Máy chủ email từ chối địa chỉ người nhận.") from exc
        except (smtplib.SMTPException, OSError) as exc:
            # OSError covers refused connections and the socket timeout.
            raise MailError(
                "Không gửi được email; kiểm tra kết nối rồi bấm Gửi lại email."
            ) from exc

    @staticmethod
    def _deliver(message: EmailMessage) -> None:
        settings = get_settings()
        timeout = settings.smtp_timeout_seconds
        context = ssl.create_default_context()
        client: smtplib.SMTP
        if settings.smtp_security == "ssl":
            client = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=timeout, context=context
            )
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=timeout)
        with client:
            if settings.smtp_security == "starttls":
                client.starttls(context=context)
            if settings.smtp_username:
                client.login(settings.smtp_username, settings.smtp_password)
            client.send_message(message)


_mailer = SmtpMailer()


def get_mailer() -> Mailer:
    return _mailer
