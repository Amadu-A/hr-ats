# src/infrastructure/email.py
"""SMTP SSL/STARTTLS и MIME-вложения; тестовый режим полностью заменяет получателей."""

from __future__ import annotations

import mimetypes
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from domain.common import BusinessError


class SMTPAdapter:
    """Создаёт соединение только в worker после durable отметки попытки."""

    def __init__(self, policy):
        """Принимает сетевую политику без credentials в экземпляре клиента."""
        self.policy = policy

    def _connect(self, config: dict, secrets: dict):
        """Устанавливает зашифрованный SMTP и выполняет authentication с конечным timeout."""
        self.policy.validate("smtp", config)
        self.policy.assert_public_host(config["host"])
        context = ssl.create_default_context()
        if config["encryption"] == "ssl":
            client = smtplib.SMTP_SSL(
                config["host"], config["port"], timeout=config["timeout_seconds"], context=context
            )
        else:
            client = smtplib.SMTP(config["host"], config["port"], timeout=config["timeout_seconds"])
            client.starttls(context=context)
        try:
            client.login(config["username"], secrets["password"])
        except Exception:
            client.close()
            raise
        return client

    def check(self, config: dict, secrets: dict) -> None:
        """Проверяет реальную авторизацию и NOOP без отправки письма."""
        with self._connect(config, secrets) as client:
            code, _ = client.noop()
            if code != 250:
                raise BusinessError("smtp_noop", "SMTP не подтвердил готовность.", 502)

    def send(
        self, config: dict, secrets: dict, delivery: dict, attachments: list[tuple[str, bytes]]
    ) -> None:
        """Подтверждает SMTP DATA; исключение после начала отправки трактуется как неопределённый исход."""
        recipient = (
            config.get("test_recipient") if config.get("test_mode", True) else delivery["recipient"]
        )
        if not recipient or "@" not in recipient or any(ch in recipient for ch in "\r\n"):
            raise BusinessError("recipient_missing", "Не настроен корректный получатель письма.")
        message = EmailMessage()
        message["From"] = formataddr((config["from_name"], config["from_address"]))
        message["To"] = recipient
        message["Subject"] = ("[ТЕСТ HR ATS] " if config.get("test_mode", True) else "") + delivery[
            "subject"
        ]
        message["Message-ID"] = f"<{delivery['id']}@hr-ats.local>"
        message.set_content(delivery["body"])
        for name, content in attachments:
            maintype, subtype = (mimetypes.guess_type(name)[0] or "application/octet-stream").split(
                "/", 1
            )
            message.add_attachment(content, maintype=maintype, subtype=subtype, filename=name)
        with self._connect(config, secrets) as client:
            refused = client.send_message(
                message, from_addr=config["from_address"], to_addrs=[recipient]
            )
            if refused:
                raise BusinessError("smtp_refused", "SMTP отклонил получателя.", 502)
