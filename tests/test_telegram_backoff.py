# Пауза при переподключении Telethon (зависание сервера 23.12.2026).

import asyncio

from telethon.network.connection import ConnectionTcpFull

from telegram import client as tg_client
from telegram.client import BackoffConnection


def make_conn():
    return BackoffConnection("149.154.167.51", 443, 2, loggers={
        "telethon.network.connection.connection": __import__("logging").getLogger("t"),
    })


def test_delay_grows_for_short_lived_connections():
    conn = make_conn()
    delays = []
    now = 100.0
    for _ in range(9):
        delays.append(conn.next_delay(now))
        conn._backoff_last = now
        now += 0.01
    assert delays == [0.0, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]


def test_long_lived_connection_resets_delay():
    conn = make_conn()
    conn._backoff_last = 100.0
    assert conn.next_delay(100.5) == 1.0
    conn._backoff_last = 100.5
    assert conn.next_delay(100.5 + BackoffConnection.SHORT_LIVED + 1) == 0.0


def test_connect_sleeps_before_reconnect(monkeypatch):
    sleeps, connects = [], []

    async def fake_sleep(sec):
        sleeps.append(sec)

    async def fake_connect(self, timeout=None, ssl=None):
        connects.append(timeout)

    monkeypatch.setattr(tg_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(ConnectionTcpFull, "connect", fake_connect)
    conn = make_conn()

    async def run():
        await conn.connect(timeout=5)
        await conn.connect(timeout=5)
        await conn.connect(timeout=5)

    asyncio.run(run())
    assert connects == [5, 5, 5]
    assert sleeps == [1.0, 2.0]


def test_create_client_uses_backoff_connection(monkeypatch, tmp_path):
    captured = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(tg_client, "TelegramClient", FakeClient)
    monkeypatch.setattr(tg_client, "SESSION_DIR", tmp_path)

    class Proxy:
        enabled = False
        host = ""

    class Cfg:
        api_id = 1
        api_hash = "x"
        session = "t"
        proxy = Proxy()

    tg_client.create_client(Cfg())
    assert captured["connection"] is BackoffConnection
