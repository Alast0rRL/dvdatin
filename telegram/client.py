# Фабрика Telethon-клиента: создание, авторизация, управление сессиями.
# Не выполняет никаких действий после входа в аккаунт.

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from loguru import logger
from telethon import TelegramClient
from telethon.network.connection import ConnectionTcpFull
from telethon.errors import SessionPasswordNeededError

from app.config import TelegramConfig

SESSION_DIR = Path("data/sessions")
SESSION_NAME = "dvai"


class BackoffConnection(ConnectionTcpFull):
    """TCP-соединение Telethon с паузой перед повторным подключением.

    Если Telegram (или прокси) рвёт соединение сразу после подключения,
    Telethon переподключается мгновенно — 23.12.2026 это шло сотни раз в
    секунду, забило журнал и раздуло память. Здесь каждое подключение,
    случившееся меньше чем через SHORT_LIVED с после прошлого, ждёт
    1, 2, 4 … до MAX_DELAY секунд. Долгое живое соединение сбрасывает паузу.
    """

    SHORT_LIVED = 10.0
    MAX_DELAY = 60.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._backoff_last = 0.0
        self._backoff_fails = 0

    def next_delay(self, now: float) -> float:
        """Пауза перед подключением в момент ``now`` (time.monotonic)."""
        if self._backoff_last and now - self._backoff_last < self.SHORT_LIVED:
            self._backoff_fails += 1
        else:
            self._backoff_fails = 0
        if not self._backoff_fails:
            return 0.0
        return min(self.MAX_DELAY, 2.0 ** (self._backoff_fails - 1))

    async def connect(self, timeout=None, ssl=None):
        delay = self.next_delay(time.monotonic())
        if delay:
            logger.warning(
                f"Telegram сразу рвёт соединение ({self._ip}:{self._port}) — "
                f"переподключение через {delay:.0f} с"
            )
            await asyncio.sleep(delay)
        self._backoff_last = time.monotonic()
        await super().connect(timeout=timeout, ssl=ssl)


def create_client(
    config: TelegramConfig, session_name: str | None = None,
) -> TelegramClient:
    """Создаёт TelegramClient с session-файлом в data/sessions/.

    Args:
        config: Конфигурация Telegram API (один аккаунт).
        session_name: Имя session-файла. Если не задано — берётся
            ``config.session``, иначе дефолт ``dvai``. Для нескольких
            аккаунтов имена должны быть уникальными, чтобы не делить один
            .session-файл.

    Returns:
        Экземпляр TelegramClient.
    """
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    name = session_name or config.session or SESSION_NAME
    session_path = SESSION_DIR / name

    proxy = None
    if config.proxy.enabled and config.proxy.host:
        proxy = {
            "proxy_type": config.proxy.type,
            "addr": config.proxy.host,
            "port": config.proxy.port,
            "rdns": True,
        }
        if config.proxy.username:
            proxy["username"] = config.proxy.username
            proxy["password"] = config.proxy.password
        logger.info(f"Прокси: {config.proxy.type}://{config.proxy.host}:{config.proxy.port}")

    client = TelegramClient(
        str(session_path),
        config.api_id,
        config.api_hash,
        proxy=proxy,
        connection=BackoffConnection,
    )
    logger.info("Telegram-клиент создан")
    return client


async def authorize(client: TelegramClient, phone: str) -> str | None:
    """Авторизует клиент по номеру телефона.

    Args:
        client: Экземпляр TelegramClient.
        phone: Номер телефона.

    Returns:
        Имя аккаунта или None если не удалось.
    """
    await client.connect()

    if await client.is_user_authorized():
        me = await client.get_me()
        name = me.first_name or me.username or "Unknown"
        logger.info(f"Авторизован как: {name}")
        return name

    await client.send_code_request(phone)
    code = input("\nEnter Telegram code: ")

    try:
        await client.sign_in(phone, code)
    except SessionPasswordNeededError:
        password = input("Enter 2FA password: ")
        await client.sign_in(password=password)

    if await client.is_user_authorized():
        me = await client.get_me()
        name = me.first_name or me.username or "Unknown"
        logger.info(f"Авторизован как: {name}")
        return name

    logger.warning("Authorization failed")
    return None
