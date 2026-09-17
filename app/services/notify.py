import asyncio
import logging
import smtplib
from email.message import EmailMessage

import httpx

log = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        self._chat_id = chat_id
        self._client = httpx.AsyncClient(timeout=10.0, transport=transport)

    async def send(self, title: str, message: str) -> None:
        try:
            await self._client.post(self._url, json={
                "chat_id": self._chat_id,
                "text": f"[btc-order] {title}\n{message}",
            })
        except Exception:
            log.exception("telegram notify failed")

    async def close(self) -> None:
        await self._client.aclose()


class EmailNotifier:
    def __init__(self, host: str, port: int, user: str, password: str,
                 mail_from: str, mail_to: str):
        self._host, self._port = host, port
        self._user, self._password = user, password
        self._from, self._to = mail_from, mail_to

    async def send(self, title: str, message: str) -> None:
        def _send():
            msg = EmailMessage()
            msg["From"], msg["To"] = self._from, self._to
            msg["Subject"] = f"[btc-order] {title}"
            msg.set_content(message)
            with smtplib.SMTP(self._host, self._port, timeout=10) as smtp:
                smtp.starttls()
                if self._user:
                    smtp.login(self._user, self._password)
                smtp.send_message(msg)

        try:
            await asyncio.to_thread(_send)
        except Exception:
            log.exception("email notify failed")


class Notifier:
    """Fan-out to configured channels. Empty channel list = disabled."""

    def __init__(self, channels: list | None = None):
        self._channels = channels or []

    async def send(self, title: str, message: str) -> None:
        for ch in self._channels:
            try:
                await ch.send(title, message)
            except Exception:
                log.exception("notify channel failed")


def build_notifier(settings) -> Notifier:
    channels: list = []
    if settings.alert_channel in ("telegram", "all"):
        if settings.telegram_bot_token and settings.telegram_chat_id:
            channels.append(TelegramNotifier(
                settings.telegram_bot_token, settings.telegram_chat_id))
    if settings.alert_channel in ("email", "all"):
        if settings.smtp_host and settings.mail_to:
            channels.append(EmailNotifier(
                settings.smtp_host, settings.smtp_port, settings.smtp_user,
                settings.smtp_password, settings.mail_from, settings.mail_to))
    return Notifier(channels)
