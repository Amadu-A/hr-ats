# src/core/bootstrap.py
"""Операторский bootstrap: атомарное заполнение только отсутствующих собственных секретов и AMQP probe."""

from __future__ import annotations

import argparse
import base64
import os
import secrets
import shlex
import tempfile
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class BootstrapSettings(BaseSettings):
    """Ограниченная конфигурация допускает отсутствие ключей только до их безопасного создания."""

    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)
    django_secret_key: SecretStr = SecretStr("")
    postgres_password: SecretStr = SecretStr("")
    rabbitmq_password: SecretStr = SecretStr("")
    integration_credentials_key: SecretStr = SecretStr("")
    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "hr-ats"
    rabbitmq_vhost: str = "hr-ats"
    rabbitmq_container: str = ""
    rabbitmq_ownership_confirmed: bool = False
    shared_network: str = "ai-shared"
    web_bind_ip: str = "127.0.0.1"
    web_port: int = 8093
    asr_enabled: bool = True


def initialize(
    root: Path, config: BootstrapSettings, database_exists: bool, rabbit_exists: bool
) -> None:
    """Сохраняет реальные существующие значения; при потере ключа работающей БД останавливается."""
    private = root / ".env"
    text = private.read_text(encoding="utf-8") if private.exists() else ""
    missing = [
        key
        for key in (
            "django_secret_key",
            "postgres_password",
            "rabbitmq_password",
            "integration_credentials_key",
        )
        if not getattr(config, key).get_secret_value()
    ]
    if database_exists and any(
        key in missing
        for key in ("django_secret_key", "postgres_password", "integration_credentials_key")
    ):
        raise RuntimeError(
            "Есть PostgreSQL volume, но отсутствует его пароль или ключ приложения. Восстановите исходные секреты."
        )
    if rabbit_exists and "rabbitmq_password" in missing:
        raise RuntimeError(
            "Project RabbitMQ user существует. Восстановите его пароль; автоматическая ротация запрещена."
        )
    for key in missing:
        value = (
            base64.urlsafe_b64encode(os.urandom(32)).decode()
            if key == "integration_credentials_key"
            else secrets.token_urlsafe(48)
        )
        text += (
            ("\n" if text and not text.endswith("\n") else "") + key.upper() + "=" + value + "\n"
        )
    directory = root / ".tmp/temp"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, filename = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(filename, 0o600)
        os.replace(filename, private)
    finally:
        Path(filename).unlink(missing_ok=True)
    print(
        "Созданы отсутствующие секреты: "
        + (", ".join(key.upper() for key in missing) or "не требуются")
    )


def broker_check(config: BootstrapSettings) -> None:
    """Проверяет publish/get/ack под project user и удаляет только собственные probe-ресурсы."""
    from kombu import Connection, Exchange, Producer, Queue

    user, password, vhost = (
        quote(value, safe="")
        for value in (
            config.rabbitmq_user,
            config.rabbitmq_password.get_secret_value(),
            config.rabbitmq_vhost,
        )
    )
    uri = f"amqp://{user}:{password}@{config.rabbitmq_host}:{config.rabbitmq_port}/{vhost}"
    name = "hr-ats.bootstrap." + str(uuid4())
    with Connection(
        uri, connect_timeout=5, transport_options={"confirm_publish": True}
    ) as connection:
        connection.ensure_connection(max_retries=0)
        exchange = Exchange(name, type="direct", durable=False)(connection)
        queue = Queue(name, exchange=exchange, routing_key=name, durable=False, auto_delete=True)(
            connection
        )
        try:
            queue.declare()
            Producer(connection).publish(
                {"probe": True}, exchange=exchange, routing_key=name, serializer="json", retry=False
            )
            message = queue.get(no_ack=False)
            if message is None or message.payload != {"probe": True}:
                raise RuntimeError("Project AMQP probe не получил тестовое сообщение")
            message.ack()
        finally:
            queue.delete(if_unused=False, if_empty=False)
            exchange.delete(if_unused=True)
    print("Project AMQP publish/get/ack: OK")


def main() -> None:
    """Выполняет одну ограниченную операторскую операцию без печати secret values."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=["public", "init", "broker-check", "password", "port-check", "media-init"],
    )
    parser.add_argument("--root", default="/workspace")
    parser.add_argument("--database-exists", action="store_true")
    parser.add_argument("--rabbit-exists", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    config = BootstrapSettings(_env_file=(root / ".env.example", root / ".env"))
    if (
        config.rabbitmq_user in ("shared_admin", "shared-admin", "guest", "administrator")
        or config.rabbitmq_vhost == "/"
    ):
        raise RuntimeError("Общие RabbitMQ credentials запрещены")
    if config.rabbitmq_user != "hr-ats" or config.rabbitmq_vhost != "hr-ats":
        raise RuntimeError("Bootstrap этого проекта обслуживает только username и vhost hr-ats")
    if args.command == "public":
        values = {
            "APP_RABBIT_USER": config.rabbitmq_user,
            "APP_VHOST": config.rabbitmq_vhost,
            "APP_BROKER_CONTAINER": config.rabbitmq_container,
            "APP_SHARED_NETWORK": config.shared_network,
            "APP_BIND_IP": config.web_bind_ip,
            "APP_WEB_PORT": str(config.web_port),
            "APP_ASR_ENABLED": "true" if config.asr_enabled else "false",
            "APP_OWNERSHIP_CONFIRMED": "true" if config.rabbitmq_ownership_confirmed else "false",
        }
        for key, value in values.items():
            print(key + "=" + shlex.quote(value))
    elif args.command == "init":
        initialize(root, config, args.database_exists, args.rabbit_exists)
    elif args.command == "password":
        # Единственный stdout предназначен pipe -> rabbitmqctl stdin, никогда не терминалу/логу.
        if os.isatty(1) or not config.rabbitmq_password.get_secret_value():
            raise RuntimeError("Пароль допускается передавать только через stdin pipe")
        print(config.rabbitmq_password.get_secret_value())
    elif args.command == "broker-check":
        broker_check(config)
    elif args.command == "media-init":
        media = Path("/app/private-media")
        if media.stat().st_uid not in (0, 10001):
            raise RuntimeError(
                "Неизвестный владелец project media volume; автоматическая смена запрещена"
            )
        os.chown(media, 10001, 10001)
        os.chmod(media, 0o700)
        print("Проверены владелец и права только корня project media volume")
    elif args.command == "port-check":
        import socket

        with socket.socket() as probe:
            probe.bind((config.web_bind_ip, config.web_port))
        print("Согласованный bind IP/port свободен")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Сетевые исключения могут содержать URI с credentials; показывается только безопасный тип.
        print(
            "Bootstrap остановлен: "
            + (str(error) if isinstance(error, RuntimeError) else type(error).__name__),
            file=__import__("sys").stderr,
        )
        raise SystemExit(1) from None
