# Стикер-приветствие девушке после взаимного лайка.

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.config import AppConfig, MatchGreetingConfig
from collectors.dvinchik_collector import DvinchikCollector
from collectors.dvinchik_parser import DvinchikParser
from collectors.match_greeter import MatchGreeter
from collectors.raw_worker import RawTask
from core.types import Mode
from models.raw import MessageType, ParsedMatch
from tests.mocks import async_iter
from tests.test_collector import make_config, make_db_mock

LEO = 1234060895
MATCH_URL = (
    "Отлично! Надеюсь хорошо проведете время 🙌\n\nНачинай общаться 👉 "
    "[Роза](https://t.me/Hisochkaaa?text=%D0%9F%D1%80%D0%B8%D0%B2%D0%B5%D1%82)"
)
MATCH_ID = (
    "Отлично! Надеюсь хорошо проведете время 🙌\n\nНачинай общаться 👉 "
    "[А](tg://user?id=8690954703)"
)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def make_sticker_set() -> SimpleNamespace:
    docs = [SimpleNamespace(id=1), SimpleNamespace(id=2), SimpleNamespace(id=3)]
    packs = [
        SimpleNamespace(emoticon="🔥", documents=[2]),
        SimpleNamespace(emoticon="👋", documents=[3]),
    ]
    return SimpleNamespace(documents=docs, packs=packs)


def make_client(history: list | None = None) -> AsyncMock:
    client = AsyncMock()
    client.get_input_entity = AsyncMock(return_value="peer")
    client.send_file = AsyncMock()
    client.side_effect = None
    client.return_value = make_sticker_set()

    async def iter_messages(*args, **kwargs):
        for m in history or []:
            yield m

    client.iter_messages = iter_messages
    return client


def make_db(state: str | None = None) -> MagicMock:
    db = MagicMock()
    db.get_state = AsyncMock(return_value=state)
    db.set_state = AsyncMock()
    return db


class TestMatchParsing:
    def test_username_link_without_default_text(self) -> None:
        parser = DvinchikParser(make_config().filters)
        assert parser.classify(MATCH_URL) is MessageType.MATCH
        m = parser.parse_match(MATCH_URL)
        assert m.name == "Роза" and m.telegram_username == "Hisochkaaa"

    def test_user_id_link_is_a_match(self) -> None:
        """Без @username Leo шлёт tg://user?id=… — это тоже взаимный лайк."""
        parser = DvinchikParser(make_config().filters)
        assert parser.classify(MATCH_ID) is MessageType.MATCH
        m = parser.parse_match(MATCH_ID)
        assert m.telegram_username == "" and m.telegram_user_id == 8690954703

    def test_channel_invite_ad_is_not_a_match(self) -> None:
        """Реклама Leo со ссылкой-приглашением t.me/+… — не матч (прод 2026-11-02)."""
        parser = DvinchikParser(make_config().filters)
        ad = (
            "Прокачаю твою анкету, я - автор [лучшего блога для мужчин]"
            "(https://t.me/+-B9OpKOEIl5mY2E6) (18+).\n"
            "[↪️Записаться на тату](https://t.me/+zDdT_5HDkm8xN2E6)\n"
            "[канал](https://t.me/joinchat/AAAAAE)"
        )
        assert parser.classify(ad) is not MessageType.MATCH
        assert parser.parse_match(ad) is None


class TestMatchGreeter:
    match = ParsedMatch(name="Роза", telegram_username="Hisochkaaa")

    def test_sends_only_sticker_once(self) -> None:
        db = make_db()
        client = make_client()
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        assert run(greeter.greet(client, "dvai_2", self.match, "SEMI_AUTO")) == "SENT"
        client.get_input_entity.assert_awaited_once_with("Hisochkaaa")
        sent_doc = client.send_file.await_args.args[1]
        assert sent_doc.id == 3  # 👋 приоритетнее 🔥
        client.send_message.assert_not_called()  # никакого текста
        key = db.set_state.await_args.args[0]
        assert key == "match_greeting:dvai_2:Hisochkaaa"
        assert '"SENT"' in db.set_state.await_args.args[1]

    def test_already_greeted_is_skipped(self) -> None:
        client = make_client()
        greeter = MatchGreeter(MatchGreetingConfig(), make_db(state="{}"))
        assert run(greeter.greet(client, "dvai_2", self.match, "SEMI_AUTO")) == "ALREADY"
        client.send_file.assert_not_called()

    def test_existing_chat_is_skipped(self) -> None:
        client = make_client(history=[SimpleNamespace(out=True)])
        greeter = MatchGreeter(MatchGreetingConfig(), make_db())
        assert run(greeter.greet(client, "dvai_2", self.match, "SEMI_AUTO")) == "HAS_CHAT"
        client.send_file.assert_not_called()

    def test_her_message_alone_does_not_block(self) -> None:
        """Она написала первой — наш привет всё равно уходит."""
        client = make_client(history=[SimpleNamespace(out=False)])
        greeter = MatchGreeter(MatchGreetingConfig(), make_db())
        assert run(greeter.greet(client, "dvai_2", self.match, "SEMI_AUTO")) == "SENT"

    def test_any_mode_by_default(self) -> None:
        """Ручной лайк владельца (OBSERVE) — стикер тоже уходит."""
        client = make_client()
        greeter = MatchGreeter(MatchGreetingConfig(), make_db())
        assert run(greeter.greet(client, "dvai", self.match, "OBSERVE")) == "SENT"

    def test_modes_can_be_restricted(self) -> None:
        client = make_client()
        greeter = MatchGreeter(MatchGreetingConfig(modes=["AUTO"]), make_db())
        assert run(greeter.greet(client, "dvai_2", self.match, "SEMI_AUTO")) == "DISABLED"
        client.send_file.assert_not_called()

    def test_disabled_never_sends(self) -> None:
        client = make_client()
        greeter = MatchGreeter(MatchGreetingConfig(enabled=False), make_db())
        assert run(greeter.greet(client, "dvai_2", self.match, "AUTO")) == "DISABLED"
        client.send_file.assert_not_called()

    def test_send_error_is_recorded_not_raised(self) -> None:
        db = make_db()
        client = make_client()
        client.send_file = AsyncMock(side_effect=RuntimeError("USER_PRIVACY"))
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        assert run(greeter.greet(client, "dvai_2", self.match, "AUTO")) == "ERROR"
        assert "USER_PRIVACY" in db.set_state.await_args.args[1]

    def test_unknown_user_id_resolved_via_leo_message(self) -> None:
        """tg://user?id=… без access_hash → пишем «через сообщение Leo».

        Прод 2026-11-01 (Лера, 1391890562): «Could not find the input
        entity for PeerUser» — привет не ушёл.
        """
        from telethon.tl.types import InputPeerUserFromMessage

        db = make_db()
        client = make_client()

        async def get_input_entity(target):
            if target == 1391890562:
                raise ValueError("Could not find the input entity for PeerUser")
            return "leo_peer"

        client.get_input_entity = AsyncMock(side_effect=get_input_entity)
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        match = ParsedMatch(name="Лера", telegram_user_id=1391890562)
        status = run(greeter.greet(
            client, "dvai_2", match, "AUTO", source=(LEO, 43500),
        ))
        assert status == "SENT"
        peer = client.send_file.await_args.args[0]
        assert isinstance(peer, InputPeerUserFromMessage)
        assert peer.user_id == 1391890562 and peer.msg_id == 43500

    def test_unknown_user_id_without_source_is_error(self) -> None:
        """Без сообщения Leo (перенаправление) — по-прежнему ERROR."""
        db = make_db()
        client = make_client()
        client.get_input_entity = AsyncMock(side_effect=ValueError("no entity"))
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        match = ParsedMatch(name="Лера", telegram_user_id=1391890562)
        assert run(greeter.greet(client, "dvai_2", match, "AUTO")) == "ERROR"

    def test_missing_sticker_set_does_not_mark_girl(self) -> None:
        db = make_db()
        client = make_client()
        client.side_effect = RuntimeError("STICKERSET_INVALID")
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        assert run(greeter.greet(client, "dvai_2", self.match, "AUTO")) == "NO_STICKER"
        client.send_file.assert_not_called()
        db.set_state.assert_not_called()

    def test_user_id_target(self) -> None:
        client = make_client()
        greeter = MatchGreeter(MatchGreetingConfig(), make_db())
        m = ParsedMatch(name="А", telegram_user_id=8690954703)
        assert run(greeter.greet(client, "dvai_2", m, "SEMI_AUTO")) == "SENT"
        client.get_input_entity.assert_awaited_once_with(8690954703)

    def test_pick_sticker_by_index_and_fallback(self) -> None:
        s = make_sticker_set()
        by_index = MatchGreeter(MatchGreetingConfig(sticker_index=0), None)
        assert by_index.pick_sticker(s.documents, s.packs).id == 1
        no_emoji = MatchGreeter(MatchGreetingConfig(sticker_emojis=["🌚"]), None)
        assert no_emoji.pick_sticker(s.documents, s.packs).id == 1
        assert no_emoji.pick_sticker([], []) is None


def make_state_db() -> MagicMock:
    """app_state в словаре — для паузы/очереди спам-блока."""
    store: dict[str, str] = {}
    db = MagicMock()
    db.store = store

    async def get_state(key: str) -> str | None:
        return store.get(key)

    async def set_state(key: str, value: str) -> None:
        store[key] = value

    db.get_state = AsyncMock(side_effect=get_state)
    db.set_state = AsyncMock(side_effect=set_state)
    return db


class TestSpamBlock:
    """PeerFlood («Too many requests») — пауза аккаунта, девушки в очередь."""

    roza = ParsedMatch(name="Роза", telegram_username="Hisochkaaa")
    olesya = ParsedMatch(name="Олеся", telegram_username="lkk263")

    @staticmethod
    def _flood() -> Exception:
        from telethon.errors import PeerFloodError

        return PeerFloodError(request=None)

    def test_flood_pauses_account_and_queues_girl(self) -> None:
        db = make_state_db()
        client = make_client()
        client.send_file = AsyncMock(side_effect=self._flood())
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        assert run(greeter.greet(client, "dvai", self.olesya, "AUTO")) == "SPAM_BLOCK"
        assert "match_greeting:dvai:lkk263" not in db.store  # девушку не помечаем
        assert run(greeter.paused_until("dvai")) is not None
        assert "lkk263" in db.store["match_greeting_queue:dvai"]

    def test_premium_only_girl_is_no_access_never_retried(self) -> None:
        """403 PRIVACY_PREMIUM_REQUIRED: она пишет только Premium — WARNING,
        NO_ACCESS, девушку помечаем и повторно не пробуем."""
        from telethon.errors import RPCError

        db = make_state_db()
        client = make_client()
        client.send_file = AsyncMock(
            side_effect=RPCError(
                request=None, message="PRIVACY_PREMIUM_REQUIRED", code=403,
            )
        )
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        assert run(greeter.greet(client, "dvai", self.olesya, "AUTO")) == "NO_ACCESS"
        assert "NO_ACCESS" in db.store["match_greeting:dvai:lkk263"]
        assert run(greeter.greet(client, "dvai", self.olesya, "AUTO")) == "ALREADY"
        assert client.send_file.await_count == 1

    def test_deleted_username_is_no_user_not_error(self) -> None:
        """«No user has … as username»: аккаунт удалён/сменил ник — WARNING,
        NO_USER, не ERROR (иначе окно «Ошибка бота» на сайте), не повторяем."""
        from loguru import logger

        levels: list[str] = []
        sink = logger.add(lambda m: levels.append(m.record["level"].name))
        try:
            db = make_state_db()
            client = make_client()
            client.send_file = AsyncMock(
                side_effect=ValueError('No user has "lkk263" as username')
            )
            greeter = MatchGreeter(MatchGreetingConfig(), db)
            assert run(greeter.greet(client, "dvai", self.olesya, "AUTO")) == "NO_USER"
            assert "NO_USER" in db.store["match_greeting:dvai:lkk263"]
            assert run(greeter.greet(client, "dvai", self.olesya, "AUTO")) == "ALREADY"
        finally:
            logger.remove(sink)
        assert "ERROR" not in levels and "WARNING" in levels

    def test_text_too_many_requests_is_spam_block(self) -> None:
        db = make_state_db()
        client = make_client()
        client.send_file = AsyncMock(
            side_effect=RuntimeError("Too many requests (caused by SendMediaRequest)")
        )
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        assert run(greeter.greet(client, "dvai", self.olesya, "AUTO")) == "SPAM_BLOCK"

    def test_paused_account_does_not_write_strangers(self) -> None:
        db = make_state_db()
        client = make_client()
        client.send_file = AsyncMock(side_effect=self._flood())
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        run(greeter.greet(client, "dvai", self.olesya, "AUTO"))
        client.send_file = AsyncMock()
        assert run(greeter.greet(client, "dvai", self.roza, "AUTO")) == "PAUSED"
        client.send_file.assert_not_called()
        queue = db.store["match_greeting_queue:dvai"]
        assert "lkk263" in queue and "Hisochkaaa" in queue
        # Пауза — на аккаунт: второй пишет как обычно.
        assert run(greeter.greet(client, "dvai_2", self.roza, "AUTO")) == "SENT"

    def test_retry_after_pause_sends_queue(self) -> None:
        db = make_state_db()
        client = make_client()
        client.send_file = AsyncMock(side_effect=self._flood())
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        run(greeter.greet(client, "dvai", self.olesya, "AUTO"))
        run(greeter.greet(client, "dvai", self.roza, "AUTO"))
        client.send_file = AsyncMock()
        assert run(greeter.retry_queued(client, "dvai", "AUTO")) == []  # ещё пауза
        db.store["match_greeting_pause:dvai"] = "2000-01-01T00:00:00+00:00"
        results = run(greeter.retry_queued(client, "dvai", "AUTO"))
        assert [(m.name, s) for m, s in results] == [("Олеся", "SENT"), ("Роза", "SENT")]
        assert client.send_file.await_count == 2
        assert db.store["match_greeting_queue:dvai"] == "[]"

    def test_retry_still_blocked_requeues(self) -> None:
        db = make_state_db()
        client = make_client()
        client.send_file = AsyncMock(side_effect=self._flood())
        greeter = MatchGreeter(MatchGreetingConfig(), db)
        run(greeter.greet(client, "dvai", self.olesya, "AUTO"))
        run(greeter.greet(client, "dvai", self.roza, "AUTO"))
        db.store["match_greeting_pause:dvai"] = "2000-01-01T00:00:00+00:00"
        statuses = [s for _, s in run(greeter.retry_queued(client, "dvai", "AUTO"))]
        assert statuses == ["SPAM_BLOCK", "PAUSED"]  # вторую даже не пробуем
        assert client.send_file.await_count == 2  # первая попытка + одна в retry
        queue = db.store["match_greeting_queue:dvai"]
        assert "lkk263" in queue and "Hisochkaaa" in queue


class TestCollectorGreetsOnMatch:
    def _collector(
        self, mode: str, redirects: dict[str, str] | None = None,
    ) -> tuple[DvinchikCollector, AsyncMock, AsyncMock]:
        data = make_config().model_dump()
        data["telegram"] = {
            "accounts": [
                {"api_id": 1, "api_hash": "a" * 32, "session": "dvai"},
                {"api_id": 2, "api_hash": "b" * 32, "session": "dvai_2"},
            ]
        }
        data["project"] = {"mode": mode}
        data["auto_actions"] = {
            "enabled": True, "account_session": "dvai_2", "interval_sec": 0.0,
            "account_redirects": redirects or {},
        }
        other, auto = AsyncMock(), AsyncMock()
        collector = DvinchikCollector([other, auto], make_db_mock(), AppConfig(**data))
        collector._match_greeter.greet = AsyncMock(return_value="SENT")
        collector._auto_engine.notify_owner = AsyncMock(return_value=True)
        # Привет при перенаправлении — без паузы; её чат на аккаунте матча пуст.
        collector.REDIRECT_GREET_DELAY_SEC = 0
        for c in (other, auto):
            c.iter_messages = MagicMock(side_effect=lambda *a, **k: async_iter([]))
        return collector, other, auto

    @staticmethod
    def _task(client: AsyncMock) -> RawTask:
        msg = MagicMock()
        msg.client = client
        return RawTask(
            chat_id=LEO, message_id=36339, sender_id=LEO, sender_username="",
            sender_name="", text=MATCH_URL, media_type="", entities_json="[]",
            reply_to=None, received_at="2026-10-21T18:06:27+00:00",
            msg_date="2026-10-21T18:06:27+00:00", msg=msg, raw_id=1,
            account_session="dvai_2",
        )

    def test_match_on_auto_account_greets(self) -> None:
        collector, _, auto = self._collector("SEMI_AUTO")
        run(collector._process_message(self._task(auto)))
        collector._match_greeter.greet.assert_awaited_once()
        args = collector._match_greeter.greet.await_args.args
        assert args[0] is auto and args[1] == "dvai_2" and args[3] == "SEMI_AUTO"
        assert args[2].telegram_username == "Hisochkaaa"
        collector._auto_engine.notify_owner.assert_awaited_once()

    def test_observe_greets_after_manual_like(self) -> None:
        """Сам лайкнул в OBSERVE → взаимный лайк → стикер всё равно уходит."""
        collector, _, auto = self._collector("OBSERVE")
        run(collector._process_message(self._task(auto)))
        collector._match_greeter.greet.assert_awaited_once()
        assert collector._match_greeter.greet.await_args.args[3] == "OBSERVE"

    def test_other_account_greets_from_its_own_client(self) -> None:
        """Матч на втором аккаунте — пишем с него же."""
        collector, other, _ = self._collector("SEMI_AUTO")
        task = self._task(other)
        task.account_session = "dvai"
        run(collector._process_message(task))
        args = collector._match_greeter.greet.await_args.args
        assert args[0] is other and args[1] == "dvai"

    def test_redirected_account_greets_from_target(self) -> None:
        """Стрелка в шапке: dvai_2 в бане → привет уходит с dvai."""
        collector, other, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "dvai"},
        )
        collector._engines["dvai"].notify_owner = AsyncMock(return_value=True)
        collector._db.find_match_profile = AsyncMock(return_value=None)
        run(collector._process_message(self._task(auto)))
        args = collector._match_greeter.greet.await_args.args
        assert args[0] is other and args[1] == "dvai"
        # Анкету ищем в ленте аккаунта, где был матч.
        assert collector._db.find_match_profile.await_args.args[2] == "dvai_2"
        text = collector._engines["dvai"].notify_owner.await_args.args[0]
        assert "с dvai" in text and "перенаправлено с dvai_2" in text

    def test_redirect_to_unknown_account_greets_from_own(self) -> None:
        """Цели нет среди вошедших аккаунтов → пишем как раньше, со своего."""
        collector, _, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "nope"},
        )
        run(collector._process_message(self._task(auto)))
        args = collector._match_greeter.greet.await_args.args
        assert args[0] is auto and args[1] == "dvai_2"

    def test_redirect_failure_notifies_owner(self) -> None:
        """С чужого аккаунта не достучались до девушки → владелец узнаёт."""
        collector, _, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "dvai"},
        )
        collector._match_greeter.greet = AsyncMock(return_value="ERROR")
        collector._engines["dvai"].notify_owner = AsyncMock(return_value=True)
        run(collector._process_message(self._task(auto)))
        text = collector._engines["dvai"].notify_owner.await_args.args[0]
        assert "не смог" in text and "dvai_2" in text

    def test_redirect_without_username_only_notifies(self) -> None:
        """Прод 2026-11-01 (Софа): без @username с чужого аккаунта ей не
        написать — не пишем и не роняем ERROR, статус NO_ACCESS на аккаунте
        матча и «напиши сам» владельцу (решение владельца 2026-11-02)."""
        collector, other, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "dvai"},
        )
        collector._auto_engine.notify_owner = AsyncMock(return_value=True)
        task = self._task(auto)
        task.text = MATCH_ID
        run(collector._process_message(task))
        collector._match_greeter.greet.assert_not_called()
        db = collector._db
        assert db.add_match_dialog.await_args.args == ("dvai_2", 8690954703)
        assert db.update_match_dialog.await_args.kwargs["status"] == "NO_ACCESS"
        text = collector._auto_engine.notify_owner.await_args.args[0]
        assert "нет @username" in text and "с dvai_2" in text

    def test_redirect_skipped_when_she_writes_to_match_account(self) -> None:
        """Владелец 2026-11-02: матч на основе, она пишет туда сама — со
        второго аккаунта бот ей не пишет."""
        collector, other, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "dvai"},
        )
        auto.iter_messages = MagicMock(
            side_effect=lambda *a, **k: async_iter([SimpleNamespace(out=False)])
        )
        run(collector._process_message(self._task(auto)))
        collector._match_greeter.greet.assert_not_called()
        assert auto.iter_messages.call_args.args[0] == "Hisochkaaa"
        # Владелец 2026-12-27: бот молчит, но сразу говорит, где отвечать.
        text = collector._auto_engine.notify_owner.await_args.args[0]
        assert "уже пишет на" in text and "ответь ей там сам" in text
        assert collector._auto_engine.notify_owner.await_args.kwargs == {
            "force": True,
        }

    def test_redirect_greeting_waits_in_background(self) -> None:
        """С паузой привет — отдельной задачей, очередь сообщений не ждёт."""
        collector, other, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "dvai"},
        )
        collector.REDIRECT_GREET_DELAY_SEC = 0.01

        async def go() -> None:
            await collector._process_message(self._task(auto))
            collector._match_greeter.greet.assert_not_called()
            await asyncio.sleep(0.05)

        run(go())
        args = collector._match_greeter.greet.await_args.args
        assert args[0] is other and args[1] == "dvai"

    def test_redirect_card_taken_at_match_time(self) -> None:
        """Прод 2026-11-03 (Софья, геля, килая): за паузу привета аккаунт матча
        листает дальше, «текущая» карточка уже чужая → NO_PROFILE. Карточку
        берём в момент матча."""
        collector, other, auto = self._collector(
            "SEMI_AUTO", redirects={"dvai_2": "dvai"},
        )
        collector.REDIRECT_GREET_DELAY_SEC = 0.01
        collector._engines["dvai"].notify_owner = AsyncMock(return_value=True)
        # Сразу после матча — её карточка 900; позже текущая карточка чужая.
        greet = collector._match_greeter.greet
        collector._db.find_match_card = AsyncMock(
            side_effect=lambda *a, **k: (None, 0) if greet.await_count else (3, 900)
        )
        collector._match_intro.enroll = AsyncMock(return_value=True)

        async def go() -> None:
            await collector._process_message(self._task(auto))
            await asyncio.sleep(0.05)

        run(go())
        collector._db.find_match_card.assert_awaited_once()
        assert collector._db.find_match_card.await_args.args[2] == "dvai_2"
        args = collector._match_intro.enroll.await_args
        assert args.args[1] == "dvai" and args.args[3] == 3
        assert args.kwargs == {"card_session": "dvai_2", "card_message_id": 900}

    def test_set_redirect_live(self) -> None:
        collector, _, _ = self._collector("SEMI_AUTO")
        assert collector.redirect_for("dvai_2") == ""
        collector.set_redirect("dvai_2", "dvai")
        assert collector.redirect_for("dvai_2") == "dvai"
        collector.set_redirect("dvai_2", "")
        assert collector.redirect_for("dvai_2") == ""

    def test_foreign_chat_does_not_greet(self) -> None:
        collector, _, auto = self._collector("SEMI_AUTO")
        task = self._task(auto)
        task.chat_id = 777
        run(collector._process_message(task))
        collector._match_greeter.greet.assert_not_called()

    def test_spam_block_notifies_owner(self) -> None:
        collector, _, auto = self._collector("SEMI_AUTO")
        collector._match_greeter.greet = AsyncMock(return_value="SPAM_BLOCK")
        collector._match_greeter.paused_until = AsyncMock(return_value=None)
        run(collector._process_message(self._task(auto)))
        text = collector._auto_engine.notify_owner.await_args.args[0]
        assert "спам-блоке" in text and "Роза" in text

    def test_no_access_notifies_owner_and_marks_dialog(self) -> None:
        collector, _, auto = self._collector("SEMI_AUTO")
        collector._match_greeter.greet = AsyncMock(return_value="NO_ACCESS")
        collector._db.add_match_dialog = AsyncMock()
        collector._db.update_match_dialog = AsyncMock()
        task = self._task(auto)
        task.text = MATCH_ID
        run(collector._process_message(task))
        text = collector._auto_engine.notify_owner.await_args.args[0]
        assert "Premium" in text and "сам" in text
        collector._db.update_match_dialog.assert_awaited_once()

    def test_paused_does_not_notify(self) -> None:
        collector, _, auto = self._collector("SEMI_AUTO")
        collector._match_greeter.greet = AsyncMock(return_value="PAUSED")
        run(collector._process_message(self._task(auto)))
        collector._auto_engine.notify_owner.assert_not_called()

    def test_retry_runs_per_account_and_notifies_sent(self) -> None:
        collector, other, auto = self._collector("SEMI_AUTO")
        # Уведомление шлёт движок того аккаунта, где была очередь (dvai).
        collector.auto_engine("dvai").notify_owner = AsyncMock(return_value=True)
        sent = ParsedMatch(name="Олеся", telegram_username="lkk263")
        collector._match_greeter.retry_queued = AsyncMock(
            side_effect=[[(sent, "SENT")], []]
        )
        run(collector.retry_match_greetings())
        calls = collector._match_greeter.retry_queued.await_args_list
        assert [c.args[1] for c in calls] == ["dvai", "dvai_2"]
        collector._auto_engine.notify_owner.assert_not_awaited()
        text = collector.auto_engine("dvai").notify_owner.await_args.args[0]
        assert "Олеся" in text and "очереди" in text

    def test_mode_value_passed(self) -> None:
        collector, _, auto = self._collector("AUTO")
        run(collector._process_message(self._task(auto)))
        assert collector._match_greeter.greet.await_args.args[3] == Mode.AUTO.value


class TestMatchNameKey:
    def test_decorated_names_compare_equal(self) -> None:
        """Профиль «[707𝕥𝕙] Лисёна» и ссылка матча «707𝕥𝕙 Лисёна» (профиль не
        находился, profile_id NULL): NFKC + только буквы/цифры."""
        from database.database import match_name_key

        assert match_name_key("[707𝕥𝕙] Лисёна") == match_name_key("707𝕥𝕙 Лисёна")
        assert match_name_key("_miss.E,") == match_name_key("miss.E,")
        assert match_name_key("Роза 🌹") == match_name_key("роза")
        assert match_name_key("Роза") != match_name_key("Лисёна")
        assert match_name_key(",") == ","  # пустое имя не склеивается с другим
