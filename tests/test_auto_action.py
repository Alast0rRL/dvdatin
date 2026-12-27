# Unit-тесты Stage 7: AutoActionEngine (авто-действия ❤️/👎).

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from telethon.errors import FloodWaitError

from tests.mocks import make_tg_client

import pytest

from collectors.auto_action import (
    AutoActionEngine,
    DISLIKE_TEXT,
    LIKE_LIMIT_STATE_KEY,
    LIKE_TEXT,
    MESSAGE_BUTTON_TEXT,
    MESSAGE_PROMPT_MARKERS,
)
from app.config import AutoActionsConfig, LikeActionConfig, LikeMessageConfig
from core.types import Mode
from models.decision import AIDecision


def make_auto_config(**overrides) -> AutoActionsConfig:
    defaults = {
        "enabled": True,
        "account_session": "dvai_2",
        "interval_sec": 0.0,  # тесты: без реальной задержки
    }
    # Flat-переопределения вида like_enabled / like_message_enabled / like_message_text
    # раскладываем во вложенные like / like_message (Decision != Action, §30).
    like = {**
        {"enabled": True},
    }
    like_msg = {**
        {"enabled": True, "text": "Берем)"},
    }
    for k in list(overrides):
        if k == "like_enabled":
            like["enabled"] = overrides.pop(k)
        elif k == "like_message_enabled":
            like_msg["enabled"] = overrides.pop(k)
        elif k == "like_message_text":
            like_msg["text"] = overrides.pop(k)
    defaults.update(overrides)
    defaults["like"] = LikeActionConfig(**like)
    defaults["like_message"] = LikeMessageConfig(**like_msg)
    return AutoActionsConfig(**defaults)


def make_client() -> AsyncMock:
    client = make_tg_client()
    client.is_connected.return_value = True
    client.send_message = AsyncMock(return_value=MagicMock())
    client.forward_messages = AsyncMock(return_value=MagicMock())
    return client


def make_engine(
    mode: Mode = Mode.SEMI_AUTO,
    client: AsyncMock | None = None,
    config: AutoActionsConfig | None = None,
    chat_id: int = 1234060895,
    notify_client: AsyncMock | None = None,
    db: object | None = None,
    account_session: str = "",
) -> AutoActionEngine:
    return AutoActionEngine(
        client=client if client is not None else make_client(),
        config=config if config is not None else make_auto_config(),
        mode=mode,
        chat_id=chat_id,
        notify_client=notify_client,
        db=db,
        account_session=account_session,
    )


class TestAutoActionGate:
    def test_disabled_in_observe_mode(self) -> None:
        e = make_engine(mode=Mode.OBSERVE)
        assert e.enabled is False

    def test_enabled_in_semi_auto(self) -> None:
        assert make_engine(mode=Mode.SEMI_AUTO).enabled is True

    def test_enabled_in_auto(self) -> None:
        assert make_engine(mode=Mode.AUTO).enabled is True

    def test_disabled_when_config_off(self) -> None:
        e = make_engine(config=make_auto_config(enabled=False))
        assert e.enabled is False

    def test_disabled_without_client(self) -> None:
        e = AutoActionEngine(
            client=None,
            config=make_auto_config(),
            mode=Mode.SEMI_AUTO,
            chat_id=1234060895,
        )
        assert e.enabled is False

    def test_observe_returns_gate(self) -> None:
        e = make_engine(mode=Mode.OBSERVE)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE)
        )
        assert result == "GATE"


class TestAutoActionExec:
    def test_like_sends_composer_button_without_heart(self) -> None:
        """LIKE → без ❤️: сразу кнопка композера «💌 📹 🎤» (цепочка «Берем)»)."""
        client = make_client()
        e = make_engine(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1, message_id=900)
        )
        assert result == "LIKE"
        texts = [c.args[1] for c in client.send_message.call_args_list]
        assert texts[0] == MESSAGE_BUTTON_TEXT
        assert LIKE_TEXT not in texts

    def test_like_without_message_id_is_gated(self) -> None:
        """Без message_id цепочку завести нельзя — голый ❤️ не шлём."""
        client = make_client()
        e = make_engine(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE)
        )
        assert result == "GATE"
        client.send_message.assert_not_called()

    def test_dislike_sends_thumbsdown(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE)
        )
        assert result == "DISLIKE"
        args, _ = client.send_message.call_args
        assert args[1] == DISLIKE_TEXT

    def test_review_returns_review_and_sends_nothing(self) -> None:
        """REVIEW → бот не действует сам: ждёт ручное решение владельца.

        Никакого транспортного 👎: анкета остаётся активной, чтобы владелец
        сам поставил лайк/дизлайк (или написал). Возврат "REVIEW" — сигнал,
        что авто-действие не отправлено.
        """
        client = make_client()
        e = make_engine(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.REVIEW)
        )
        assert result == "REVIEW"
        # Основное действие НЕ отправлено (нет ❤️/👎 в чат Leo).
        client.send_message.assert_not_called()
        client.forward_messages.assert_not_called()

    def test_review_notifies_owner_when_message_id_given(self) -> None:
        """REVIEW с card → владельцу уведомление «нужно действие» (без 👎)."""
        client = make_client()
        e = make_engine(
            client=client, config=make_auto_config(notify_chat_id=8525808108),
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.REVIEW, profile_id=1,
                message_id=900, reasons=["NO_FEATURES_FOUND"],
            )
        )
        assert result == "REVIEW"
        # Карточка пересылается владельцу.
        client.forward_messages.assert_awaited_once()
        # Сообщение-действие в чат Leo НЕ отправлено; есть только уведомление.
        assert client.send_message.call_count == 1
        text = client.send_message.call_args.args[1]
        assert "Нужно твоё решение" in text
        assert "дизлайк" in text.lower()

    def test_none_decision_skips(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(None)
        )
        assert result == "SKIP"
        client.send_message.assert_not_called()

    def test_error_on_send_raises_auto_action_error(self) -> None:
        from collectors.auto_action import AutoActionError

        client = make_client()
        client.send_message = AsyncMock(side_effect=RuntimeError("network"))
        e = make_engine(client=client)
        with pytest.raises(AutoActionError):
            asyncio.get_event_loop().run_until_complete(
                e.maybe_act(AIDecision.DISLIKE, profile_id=1, message_id=900)
            )


class TestOutgoingPersisted:
    """Наши исходящие пишутся в raw_messages — лента = зеркало Telegram-чата.

    Коллектор полагается на эхо-событие Telethon (``NewMessage(outgoing=True)``),
    но оно приходит не всегда, из-за чего 👎/❤️/кнопки/«Берем)» пропадали из
    ленты. Движок сам сохраняет отправленное (id известен из send_message).
    """

    def _client_with_message(self, tm_id: int = 4242) -> AsyncMock:
        client = make_client()
        msg = MagicMock()
        msg.id = tm_id
        msg.sender_id = 8525808108
        msg.date = datetime(2026, 10, 19, 17, 28, 44)
        client.send_message = AsyncMock(return_value=msg)
        return client

    def test_dislike_saved_as_outgoing(self) -> None:
        db = MagicMock()
        db.save_raw_message = AsyncMock(return_value=1)
        client = self._client_with_message(4242)
        e = make_engine(client=client, db=db, account_session="dvai_2")
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=1, message_id=900)
        )
        assert result == "DISLIKE"
        db.save_raw_message.assert_awaited_once()
        kw = db.save_raw_message.call_args.kwargs
        assert kw["telegram_message_id"] == 4242
        assert kw["is_outgoing"] is True
        assert kw["account_session"] == "dvai_2"
        assert kw["chat_id"] == 1234060895
        assert kw["text"] == DISLIKE_TEXT

    def test_button_press_saved_as_outgoing(self) -> None:
        db = MagicMock()
        db.save_raw_message = AsyncMock(return_value=1)
        client = self._client_with_message(777)
        e = make_engine(client=client, db=db, account_session="dvai_2")
        ok = asyncio.get_event_loop().run_until_complete(
            e.send_text("\U0001F680 Смотреть анкеты")
        )
        assert ok is True
        kw = db.save_raw_message.call_args.kwargs
        assert kw["telegram_message_id"] == 777
        assert kw["is_outgoing"] is True

    def test_no_db_does_not_break_send(self) -> None:
        client = self._client_with_message(1)
        e = make_engine(client=client)  # db=None
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE)
        )
        assert result == "DISLIKE"

    def test_persist_error_does_not_break_send(self) -> None:
        db = MagicMock()
        db.save_raw_message = AsyncMock(side_effect=RuntimeError("db down"))
        client = self._client_with_message(5)
        e = make_engine(client=client, db=db)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE)
        )
        assert result == "DISLIKE"

    def test_message_without_id_is_not_persisted(self) -> None:
        db = MagicMock()
        db.save_raw_message = AsyncMock(return_value=1)
        client = make_client()
        msg = MagicMock()
        msg.id = None
        client.send_message = AsyncMock(return_value=msg)
        e = make_engine(client=client, db=db)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE)
        )
        assert result == "DISLIKE"
        db.save_raw_message.assert_not_awaited()


class TestAutoActionRateLimit:
    def test_rate_limit_delays_between_actions(self) -> None:
        import time

        client = make_client()
        e = make_engine(
            client=client, config=make_auto_config(interval_sec=0.05)
        )
        loop = asyncio.get_event_loop()
        # Меряем интервал между САМИМИ отправками 👎 в чат Leo: движок отсчитывает
        # его от отправки, а не от конца maybe_act (уведомление владельцу после
        # отправки под нагрузкой съедало часть окна — тест флакал).
        sent_at: list[float] = []

        async def _record(target, text, *args, **kwargs):
            if text == "\U0001F44E":
                sent_at.append(time.monotonic())
            return MagicMock(id=len(sent_at))

        client.send_message.side_effect = _record
        # 👎 дважды: LIKE открывает композер и отложил бы второе действие,
        # поэтому для проверки rate-limit берём один тип действия.
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=1, message_id=901)
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=2, message_id=902)
        )
        assert len(sent_at) == 2
        # Второе действие должно подождать >= interval_sec (с допуском таймера).
        assert sent_at[1] - sent_at[0] >= 0.045


class TestAutoActionConfig:
    def test_defaults(self) -> None:
        c = AutoActionsConfig()
        assert c.enabled is False
        assert c.account_session == ""
        # Малый интервал: Leo принимает ❤️/👎 только пока карточка на экране,
        # при 10 с реакция уезжала на 1–3 карточки вперёд.
        assert c.interval_sec == 2.0
        assert c.notify_chat_id == 0

    def test_interval_positive(self) -> None:
        with pytest.raises(Exception):
            AutoActionsConfig(interval_sec=-1)


class TestAutoActionStaleCard:
    """Гейт «реакция — в свою карточку» (Leo держит одну активную карточку).

    Прод-баг: лента листается САМА (~каждые 2–10 с), а реакция уходила с
    лагом 10–30 с → 54 промаха из 60 попадали на ЧУЖУЮ анкету. Теперь
    устаревшая карточка пропускается (возврат "STALE", ничего не отправляется).
    """

    def test_reaction_skipped_for_stale_card(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        # На экране уже карточка 25355, а решение считается для 25350.
        e.note_card(1234060895, 25355)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, message_id=25350)
        )
        assert result == "STALE"
        client.send_message.assert_not_called()

    def test_stale_skip_beats_composer_defer(self) -> None:
        """Устаревшая карточка отбрасывается сразу, не попадая в отложенные."""
        client = make_client()
        e = make_engine(client=client)
        # Открытый композер: цепочка ждёт «Отправь текст…».
        e._pending_chains[100] = {"stage": "AWAIT_PROMPT", "opened_at": time.time()}
        e.note_card(1234060895, 300)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, message_id=200)
        )
        assert result == "STALE"
        assert e._deferred is None
        client.send_message.assert_not_called()

    def test_current_card_still_reacted(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        e.note_card(1234060895, 25350)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, message_id=25350)
        )
        assert result == "DISLIKE"
        client.send_message.assert_called_once()
        args, _ = client.send_message.call_args
        assert args[1] == DISLIKE_TEXT

    def test_stale_like_message_chain_not_started(self) -> None:
        """LIKE_AND_MESSAGE на устаревшей карточке: ни ❤️, ни цепочка."""
        client = make_client()
        e = make_engine(
            client=client,
            config=make_auto_config(like_message_enabled=True),
        )
        e.note_card(1234060895, 555)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, message_id=550, informative=True,
            )
        )
        assert result == "STALE"
        assert e._pending_chains == {}
        client.send_message.assert_not_called()

    def test_unknown_card_is_not_stale(self) -> None:
        """Без отметки от хендлера гейт не включается (тесты/ручные send)."""
        client = make_client()
        e = make_engine(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, message_id=25350)
        )
        assert result == "LIKE"

    def test_note_card_is_monotonic(self) -> None:
        e = make_engine()
        e.note_card(1234060895, 300)
        e.note_card(1234060895, 200)  # поздняя доставка старой карточки
        assert e.is_stale_card(1234060895, 200) is True
        assert e.is_stale_card(1234060895, 300) is False

    def test_deferred_reaction_dropped_when_card_gone(self) -> None:
        """Отложенная реакция на устаревшую карточку не отправляется."""
        client = make_client()
        e = make_engine(client=client)
        e._pending_chains[100] = {"stage": "AWAIT_PROMPT", "opened_at": time.time()}
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, message_id=200)
        )
        assert e._deferred is not None
        # Пока композер был открыт, Leo показал более новую карточку.
        e.note_card(1234060895, 201)
        loop.run_until_complete(e._flush_deferred())
        client.send_message.assert_not_called()


    def test_deferred_reaction_skipped_when_card_already_logged(self) -> None:
        """Карточку уже разобрали — отложенный 👎 не уходит второй раз.

        Прод 2026-11-01: UNIQUE в ``_flush_deferred`` — второй 👎 на ту же
        карточку попадал на следующую анкету.
        """
        client = make_client()
        db = MagicMock()
        db.has_reaction_for_message = AsyncMock(return_value=True)
        db.record_auto_action = AsyncMock()
        e = make_engine(client=client, db=db)
        e._pending_chains[100] = {"stage": "AWAIT_PROMPT", "opened_at": time.time()}
        loop = asyncio.get_event_loop()
        loop.run_until_complete(e.maybe_act(AIDecision.DISLIKE, message_id=200))
        e._pending_chains.clear()
        loop.run_until_complete(e._flush_deferred())
        client.send_message.assert_not_called()
        db.record_auto_action.assert_not_called()

    def test_direct_action_clears_deferred_copy(self) -> None:
        """Карточку разобрали напрямую — её отложенная копия снимается."""
        client = make_client()
        e = make_engine(client=client)
        e._pending_chains[100] = {"stage": "AWAIT_PROMPT", "opened_at": time.time()}
        loop = asyncio.get_event_loop()
        loop.run_until_complete(e.maybe_act(AIDecision.DISLIKE, message_id=200))
        e._pending_chains.clear()
        assert loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, message_id=200)
        ) == "DISLIKE"
        assert e._deferred is None


class TestAutoActionRuntimeMode:
    """Динамическое переключение режима на лету (ControlBot)."""

    def test_mode_setter_updates_gate(self) -> None:
        # Начинаем в OBSERVE → выключено.
        e = make_engine(mode=Mode.OBSERVE)
        assert e.enabled is False
        # Включаем SEMI_AUTO на лету.
        e.mode = Mode.SEMI_AUTO
        assert e.enabled is True

    def test_turn_off_at_runtime(self) -> None:
        e = make_engine(mode=Mode.SEMI_AUTO)
        assert e.enabled is True
        e.mode = Mode.OBSERVE
        assert e.enabled is False

    def test_mode_setter_persists_value(self) -> None:
        e = make_engine(mode=Mode.OBSERVE)
        e.mode = Mode.SEMI_AUTO
        assert e.mode == Mode.SEMI_AUTO
        assert e.mode_label == "SEMI_AUTO"


class TestAutoActionNotify:
    """Уведомления владельцу о лайке/дизлайке.

    Два режима: явный ``notify_chat_id > 0`` и авто-режим (0 + notify_client),
    когда уведомление уходит на «другой» аккаунт (Бармалей↔Меланхолик).
    """
    def _notify_engine(self, notify_chat_id: int = 8525808108) -> tuple[AsyncMock, AutoActionEngine]:
        client = make_client()
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=notify_chat_id),
        )
        return client, e

    def test_no_notify_when_disabled(self) -> None:
        client, e = self._notify_engine(notify_chat_id=0)
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1, message_id=900)
        )
        client.forward_messages.assert_not_called()
        # Основное действие всё равно отправлено: кнопка композера (без ❤️).
        texts = [c.args[1] for c in client.send_message.call_args_list]
        assert texts == [MESSAGE_BUTTON_TEXT]

    def test_no_notify_without_message_id(self) -> None:
        client, e = self._notify_engine()
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1)
        )
        # Без карточки цепочка невозможна → ничего не отправляем и не уведомляем.
        assert result == "GATE"
        client.forward_messages.assert_not_called()
        client.send_message.assert_not_called()

    def test_like_forwards_and_explains(self) -> None:
        client, e = self._notify_engine()
        reasons = ["Фотографии выше среднего качества", "Проанализировано 2 фото"]
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=1,
                message_id=900, reasons=reasons,
            )
        )
        assert result == "LIKE"
        client.forward_messages.assert_awaited_once_with(
            8525808108, 900, from_peer=1234060895
        )
        # Два сообщения: кнопка композера «💌 📹 🎤» (без ❤️), затем объяснение.
        assert client.send_message.call_count == 2
        assert client.send_message.call_args_list[0].args[1] == MESSAGE_BUTTON_TEXT
        explain_call = client.send_message.call_args_list[1]
        text = explain_call.args[1]
        assert text.startswith("❤️ Лайк")
        assert "Фотографии выше среднего качества" in text
        assert "Проанализировано 2 фото" in text

    def test_dislike_explains(self) -> None:
        client, e = self._notify_engine()
        reasons = ["CITY_OUT_OF_RANGE", "Возраст не подходит"]
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.DISLIKE, profile_id=1,
                message_id=901, reasons=reasons,
            )
        )
        assert result == "DISLIKE"
        explain_call = client.send_message.call_args_list[1]
        text = explain_call.args[1]
        assert text.startswith("👎 Дизлайк")
        assert "Город не в списке" in text
        assert "Возраст не подходит" in text

    def test_dislike_notify_can_be_disabled(self) -> None:
        """notify_dislikes=false: 👎 уходит Leo, но владельцу не пересылаем."""
        client = make_client()
        e = make_engine(
            client=client,
            config=make_auto_config(
                notify_chat_id=8525808108, notify_dislikes=False,
            ),
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=1, message_id=901)
        )
        assert result == "DISLIKE"
        client.forward_messages.assert_not_called()
        texts = [c.args[1] for c in client.send_message.call_args_list]
        assert texts == ["\U0001F44E"]

    def test_like_notify_kept_when_dislikes_disabled(self) -> None:
        client = make_client()
        e = make_engine(
            client=client,
            config=make_auto_config(
                notify_chat_id=8525808108, notify_dislikes=False,
            ),
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1, message_id=900)
        )
        client.forward_messages.assert_awaited_once()

    def test_review_notify_explains_no_data(self) -> None:
        """REVIEW → уведомление «нужно решение» с причиной, без отправки 👎."""
        client, e = self._notify_engine()
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.REVIEW, profile_id=1,
                message_id=901, reasons=["NO_FEATURES_FOUND"],
            )
        )
        # Действие в чат Leo не отправляется (нет ❤️/👎); владельцу — одно
        # уведомление «нужно решение» + пересылка карточки.
        client.forward_messages.assert_awaited_once()
        assert client.send_message.call_count == 1
        text = client.send_message.call_args.args[1]
        assert "Нужно твоё решение" in text
        assert "Мало информации в анкете" in text

    def test_decision_codes_are_filtered_out(self) -> None:
        client, e = self._notify_engine()
        reasons = ["LIKE_THRESHOLD", "BELOW_THRESHOLDS", "Фото выше среднего"]
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=1,
                message_id=902, reasons=reasons,
            )
        )
        text = client.send_message.call_args_list[1].args[1]
        assert "LIKE_THRESHOLD" not in text
        assert "BELOW_THRESHOLDS" not in text
        assert "Фото выше среднего" in text

    def test_user_skip_label_humanized(self) -> None:
        client, e = self._notify_engine()
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.DISLIKE, profile_id=1,
                message_id=903, reasons=["USER_SKIP:курит"],
            )
        )
        text = client.send_message.call_args_list[1].args[1]
        assert "Ваша стоп-метка: курит" in text

    def test_notify_error_does_not_break_action(self) -> None:
        client, e = self._notify_engine()
        client.forward_messages = AsyncMock(side_effect=RuntimeError("network"))
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=1,
                message_id=904, reasons=["ok"],
            )
        )
        # Действие не должно падать из-за ошибки уведомления.
        assert result == "LIKE"

    def test_empty_reasons_skips_explanation(self) -> None:
        client, e = self._notify_engine()
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1, message_id=905)
        )
        # Пересылка есть, но пояснение не отправляется (нет причин): только кнопка.
        client.forward_messages.assert_awaited_once()
        assert client.send_message.call_count == 1
        assert client.send_message.call_args.args[1] == MESSAGE_BUTTON_TEXT

    def test_notify_drops_stale_evidence_for_truncated_card(self) -> None:
        """Уведомление «нужно решение» не цитирует старое описание усечённой карточки."""
        client, e = self._notify_engine()
        reasons = [
            "POSITIVE:relocated_to_spb:алина санкт-петербург ток переехала в питер",
        ]
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.REVIEW, profile_id=1,
                message_id=906, reasons=reasons,
                card_text="Алина, 18, Санкт-Петербург",
            )
        )
        # Одно уведомление владельцу: цитата «переехала» должна отсутствовать.
        explain_call = client.send_message.call_args
        text = explain_call.args[1]
        assert "Нужно твоё решение" in text
        assert "переехала" not in text
        assert "Переехала в СПб" in text

    def _notify_client_with_me(self, user_id: int = 1753676469) -> AsyncMock:
        nc = make_client()
        me = MagicMock()
        me.id = user_id
        nc.get_me = AsyncMock(return_value=me)
        return nc

    def test_auto_notify_goes_to_other_account(self) -> None:
        """notify_chat_id=0 + notify_client → уведомление на другой аккаунт."""
        client = make_client()
        notify_client = self._notify_client_with_me(user_id=1753676469)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=0),
            notify_client=notify_client,
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=1,
                message_id=910, reasons=["ok"],
            )
        )
        assert result == "LIKE"
        notify_client.get_me.assert_awaited_once()
        client.forward_messages.assert_awaited_once_with(
            1753676469, 910, from_peer=1234060895
        )
        # Два сообщения: кнопка композера, затем объяснение — на Меланхолика.
        assert client.send_message.call_count == 2
        explain_call = client.send_message.call_args_list[1]
        assert explain_call.args[0] == 1753676469

    def test_auto_notify_me_is_cached(self) -> None:
        """user_id другого аккаунта кешируется (get_me не дёргается повторно)."""
        client = make_client()
        notify_client = self._notify_client_with_me(user_id=1753676469)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=0, interval_sec=0.0),
            notify_client=notify_client,
        )
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1, message_id=911, reasons=["a"])
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=2, message_id=912, reasons=["b"])
        )
        # get_me вызывается один раз (кеш).
        assert notify_client.get_me.await_count == 1

    def test_auto_notify_skipped_without_notify_client(self) -> None:
        """notify_chat_id=0 и нет notify_client → уведомление пропускается."""
        client = make_client()
        e = make_engine(client=client, config=make_auto_config(notify_chat_id=0))
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=1, message_id=913)
        )
        client.forward_messages.assert_not_called()
        # Основное действие отправлено (кнопка композера, без ❤️).
        assert client.send_message.call_count == 1


@pytest.mark.real_notify_switch
class TestTelegramNotifySwitch:
    """Владелец, 2026-11-01: аккаунты не пересылают друг другу ничего.

    ``auto_actions.notify_telegram`` по умолчанию False — ни пересылок
    анкет, ни причин, ни служебных сообщений («Ошибка бота» тоже).
    """

    def test_default_sends_nothing_to_owner(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        e._notify_chat_id = 555
        loop = asyncio.get_event_loop()
        assert loop.run_until_complete(e.notify_owner("текст")) is False
        loop.run_until_complete(e._notify("LIKE", profile_id=1, message_id=10))
        loop.run_until_complete(
            e._notify_needs_action(profile_id=1, message_id=10)
        )
        client.send_message.assert_not_called()
        client.forward_messages.assert_not_called()

    def test_reactions_still_go_to_leo(self) -> None:
        """Выключенные уведомления не мешают 👎 в чат Leo."""
        client = make_client()
        e = make_engine(client=client)
        e._notify_chat_id = 555
        assert asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=1, message_id=10)
        ) == "DISLIKE"
        assert [c.args[1] for c in client.send_message.await_args_list] == [DISLIKE_TEXT]
        client.forward_messages.assert_not_called()

    def test_force_sends_even_when_off(self) -> None:
        """Владелец 2026-12-27: «уже пишет на … ответь ей там» — в Telegram."""
        client = make_client()
        e = make_engine(client=client)
        e._notify_chat_id = 555
        assert asyncio.get_event_loop().run_until_complete(
            e.notify_owner("текст", force=True)
        ) is True
        assert client.send_message.await_args.args == (555, "текст")

    def test_switch_on_sends_again(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        e._config.notify_telegram = True
        e._notify_chat_id = 555
        assert asyncio.get_event_loop().run_until_complete(
            e.notify_owner("текст")
        ) is True


class TestNotifyFloodWait:
    """FloodWait на уведомлениях владельцу — пауза, а не «Ошибка бота».

    Прод 2026-11-01: «ошибка служебного уведомления: A wait of 195 seconds
    is required (caused by SendMessageRequest)» ×3 — бот продолжал слать.
    """

    @staticmethod
    def _flood() -> FloodWaitError:
        return FloodWaitError(request=None, capture=195)

    def test_flood_pauses_and_queues_owner_notice(self) -> None:
        client = make_client()
        client.send_message = AsyncMock(side_effect=self._flood())
        e = make_engine(client=client)
        e._notify_chat_id = 555
        loop = asyncio.get_event_loop()
        with patch("collectors.auto_action.logger") as log:
            assert loop.run_until_complete(e.notify_owner("первое")) is False
            log.error.assert_not_called()
            log.warning.assert_called()
        assert e._notify_paused()
        # Пока пауза — в Telegram не идём вовсе, текст копится.
        client.send_message.reset_mock()
        assert loop.run_until_complete(e.notify_owner("второе")) is False
        client.send_message.assert_not_called()
        assert e._notify_backlog == ["первое", "второе"]

    def test_backlog_sent_once_after_pause(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        e._notify_chat_id = 555
        e._notify_backlog = ["первое", "второе"]
        e._notify_paused_until = time.time() - 1
        assert asyncio.get_event_loop().run_until_complete(
            e.notify_owner("третье")
        ) is True
        texts = [c.args[1] for c in client.send_message.await_args_list]
        assert len(texts) == 2
        assert "первое" in texts[0] and "второе" in texts[0]
        assert texts[1] == "третье"
        assert e._notify_backlog == []

    def test_card_forward_skipped_while_paused(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        e._notify_chat_id = 555
        e._notify_paused_until = time.time() + 100
        asyncio.get_event_loop().run_until_complete(
            e._notify("LIKE", profile_id=1, message_id=10)
        )
        client.forward_messages.assert_not_called()
        client.send_message.assert_not_called()


class TestComposerRecovery:
    """Восстановление «зависшего» композера + служебное уведомление владельцу."""

    def _engine(self, **cfg) -> AutoActionEngine:
        client = make_client()
        return make_engine(client=client, config=make_auto_config(**cfg))

    def test_is_composer_prompt_detects_prompt(self) -> None:
        assert AutoActionEngine.is_composer_prompt(
            "Отправь текст, видео или голосовое(до 15сек)."
        ) is True
        assert AutoActionEngine.is_composer_prompt(
            "Полина, 19, Санкт-Петербург"
        ) is False

    def test_recover_open_composer_sends_like_message(self) -> None:
        """Leo ждёт текст — движок досылает «Берем)» и разблокирует ленту."""
        e = self._engine()
        ok = asyncio.get_event_loop().run_until_complete(
            e.recover_open_composer("Отправь текст, видео или голосовое.")
        )
        assert ok is True
        assert (1234060895, "Берем)") in [
            c.args for c in e.client.send_message.call_args_list
        ]

    def test_recover_disabled_when_like_message_off(self) -> None:
        e = self._engine(like_message_enabled=False)
        asyncio.get_event_loop().run_until_complete(
            e.recover_open_composer("Отправь текст, видео или голосовое")
        )
        e.client.send_message.assert_not_called()

    def test_is_composer_prompt_marker_satisfies_all(self) -> None:
        """Все маркеры композера распознаются."""
        for marker in MESSAGE_PROMPT_MARKERS:
            assert AutoActionEngine.is_composer_prompt(f"Leo: {marker}") is True

    def test_notify_owner_sends_to_target(self) -> None:
        client = make_client()
        notify_client = AsyncMock()
        notify_client.get_me = AsyncMock(return_value=MagicMock(id=1753676469))
        e = make_engine(
            client=client, notify_client=notify_client,
            config=make_auto_config(notify_chat_id=0),
        )
        ok = asyncio.get_event_loop().run_until_complete(
            e.notify_owner("сбой потока")
        )
        assert ok is True
        client.send_message.assert_awaited_once_with(1753676469, "сбой потока")


class TestFormatReason:
    def test_formats_filter_and_ai_reasons(self) -> None:
        text = AutoActionEngine._format_reason(
            "DISLIKE", ["CITY_OUT_OF_RANGE", "Фото низкого качества"],
        )
        assert text == "👎 Дизлайк\n• Город не в списке\n• Фото низкого качества"

    def test_filters_decision_codes(self) -> None:
        text = AutoActionEngine._format_reason("LIKE", ["LIKE_THRESHOLD"])
        assert text == "❤️ Лайк"

    def test_filters_prefix_labels(self) -> None:
        text = AutoActionEngine._format_reason(
            "DISLIKE", ["USER_SKIP:алкоголь"],
        )
        assert "• Ваша стоп-метка: алкоголь" in text

    def test_returns_empty_for_none(self) -> None:
        assert AutoActionEngine._format_reason("LIKE", None) == ""
        assert AutoActionEngine._format_reason("LIKE", []) == ""

    def test_review_labels_as_review_not_dislike(self) -> None:
        """REVIEW-уведомление — «На ревью», а не «Дизлайк»."""
        text = AutoActionEngine._format_reason(
            "REVIEW", ["NO_FEATURES_FOUND"],
        )
        assert text == "👎 На ревью\n• Мало информации в анкете"

    def test_review_no_features_is_humanized(self) -> None:
        """Детерминированный REVIEW с NO_FEATURES_FOUND пишет причину, а не вырезает её."""
        text = AutoActionEngine._format_reason("REVIEW", ["NO_FEATURES_FOUND"])
        assert "Дизлайк" not in text
        assert "Мало информации в анкете" in text

    def test_no_features_found_in_dislike_is_humanized(self) -> None:
        """NO_FEATURES_FOUND больше не вырезается как внутренний код."""
        text = AutoActionEngine._format_reason("DISLIKE", ["NO_FEATURES_FOUND"])
        assert "Мало информации в анкете" in text

    def test_evidence_quoted_from_full_card(self) -> None:
        """Evidence цитируется, если описание реально есть в текущей карточке."""
        reasons = [
            "POSITIVE:relocated_to_spb:ток переехала в питер,друзьяшек надо там да адаптация",
        ]
        full = "алина, 18, питер – ток переехала в питер,друзьяшек надо там да адаптация"
        text = AutoActionEngine._format_reason("REVIEW", reasons, card_text=full)
        assert "Переехала в СПб: ток переехала в питер" in text

    def test_evidence_quote_dropped_for_truncated_card(self) -> None:
        """Усечённая карточка без описания НЕ цитирует Евиденс из старого показа.

        Ключевой баг: повторный показ карточки «Алина, 18, Санкт-Петербург»
        (без описания) получал цитату «переехала в питер...» из старого полного
        описания профиля. Такая цитата вводит в заблуждение — текст не виден
        в текущей карточке. Остаётся только смысловой ярлык.
        """
        reasons = [
            "POSITIVE:relocated_to_spb:алина санкт-петербург ток переехала в питер,друзьяшек надо там да адаптация",
        ]
        truncated = "Алина, 18, Санкт-Петербург"
        text = AutoActionEngine._format_reason(
            "REVIEW", reasons, card_text=truncated,
        )
        assert "переехала" not in text
        assert "Переехала в СПб" in text

    def test_evidence_quoted_when_no_card_text_legacy(self) -> None:
        """Без card_text (legacy) evidence цитируется как раньше."""
        reasons = [
            "POSITIVE:relocated_to_spb:ток переехала в питер",
        ]
        text = AutoActionEngine._format_reason("REVIEW", reasons)
        assert "Переехала в СПб: ток переехала в питер" in text


class TestAutoActionIdempotency:
    """TEST GAP #13: same profile + new telegram_message_id → action allowed.

    Идемпотентность по telegram_message_id обеспечивается на уровне collector
    (has_reaction_for_message в БД), а не в движке. Движок НЕ блокирует
    повторные действия по profile_id — это позволяет ленте Leo не замирать
    при повторных показах одного и того же человека.
    """

    def test_same_profile_id_allows_repeated_actions(self) -> None:
        """Один profile_id, два разных действия — оба отправляются.

        LIKE открывает композер, поэтому чтобы проверить именно повторные
        действия по profile_id, оба раза шлём 👎 (иначе второе действие
        корректно отложится как DEFERRED).
        """
        client = make_client()
        e = make_engine(client=client)
        loop = asyncio.get_event_loop()
        r1 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=42, message_id=100)
        )
        r2 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=42, message_id=200)
        )
        assert r1 == "DISLIKE"
        assert r2 == "DISLIKE"
        assert client.send_message.await_count == 2

    def test_like_then_dislike_is_deferred_by_open_composer(self) -> None:
        """LIKE открыл композер — реакция на следующую карточку отложена."""
        client = make_client()
        e = make_engine(client=client)
        loop = asyncio.get_event_loop()
        r1 = loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=42, message_id=100)
        )
        r2 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=42, message_id=200)
        )
        assert r1 == "LIKE"
        assert r2 == "DEFERRED"

    def test_same_profile_id_allows_same_action_twice(self) -> None:
        """Два одинаковых действия подряд на один profile_id — оба проходят."""
        client = make_client()
        e = make_engine(client=client)
        loop = asyncio.get_event_loop()
        r1 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=7, message_id=301)
        )
        r2 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=7, message_id=302)
        )
        assert r1 == "DISLIKE"
        assert r2 == "DISLIKE"
        assert client.send_message.await_count == 2

    def test_no_profile_id_still_allows_repeated_actions(self) -> None:
        """Без profile_id — движок не отслеживает дубликаты."""
        client = make_client()
        e = make_engine(client=client)
        loop = asyncio.get_event_loop()
        r1 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, message_id=401)
        )
        r2 = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, message_id=402)
        )
        assert r1 == "DISLIKE"
        assert r2 == "DISLIKE"
        assert client.send_message.await_count == 2


class TestForwardAllPhotos:
    """Пересылка ВСЕХ фото анкеты (PROFILE + MEDIA_ONLY) владельцу.

    Дайвинчик шлёт анкету текстом + 1 фото (PROFILE), а дополнительные фото —
    отдельными MEDIA_ONLY-сообщениями, привязанными к профилю через
    ``profile_messages``. Раньше пересылалось только одно PROFILE-сообщение;
    теперь движок запрашивает все связанные message_id из БД через
    ``get_profile_messages`` и пересылает их списком.
    """

    def make_db(self, rows: list[dict]) -> AsyncMock:
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=rows)
        db.has_auto_action = AsyncMock(return_value=False)
        return db

    def test_forwards_all_photos_for_like(self) -> None:
        """LIKE с profile_id → пересылаются все 3 сообщения анкеты."""
        client = make_client()
        db = self.make_db([
            {"telegram_message_id": 900},
            {"telegram_message_id": 901},
            {"telegram_message_id": 902},
        ])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=7,
                message_id=900, reasons=["Фото выше среднего"],
            )
        )
        db.get_profile_messages.assert_awaited_once_with(7)
        client.forward_messages.assert_awaited_once_with(
            8525808108, [900, 901, 902], from_peer=1234060895
        )

    def test_forwards_all_photos_for_review(self) -> None:
        """REVIEW с profile_id → пересылаются все фото для ручного решения."""
        client = make_client()
        db = self.make_db([
            {"telegram_message_id": 910},
            {"telegram_message_id": 911},
            {"telegram_message_id": 912},
        ])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.REVIEW, profile_id=7,
                message_id=910, reasons=["NO_FEATURES_FOUND"],
            )
        )
        assert result == "REVIEW"
        chain = client.forward_messages.await_args
        assert chain.args[1] == [910, 911, 912]

    def test_single_message_stays_single(self) -> None:
        """Одно фото → пересылается одно сообщение (не список)."""
        client = make_client()
        db = self.make_db([{"telegram_message_id": 900}])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=7,
                message_id=900, reasons=["ok"],
            )
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, 900, from_peer=1234060895
        )

    def test_no_db_falls_back_to_single_message(self) -> None:
        """Без БД (None) → прежнее поведение: пересылается только message_id."""
        client = make_client()
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=None,
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=7, message_id=900, reasons=["a"])
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, 900, from_peer=1234060895
        )

    def test_fallback_message_included_when_missing_in_db(self) -> None:
        """PROFILE-месседж подставляется, если его нет в списке из БД."""
        client = make_client()
        db = self.make_db([
            {"telegram_message_id": 901},
            {"telegram_message_id": 902},
        ])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=7, message_id=900, reasons=["a"])
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, [901, 902, 900], from_peer=1234060895
        )

    def test_db_error_does_not_break_forward(self) -> None:
        """Ошибка запроса к БД → пересылается fallback, действие не падает."""
        client = make_client()
        db = MagicMock()
        db.get_profile_messages = AsyncMock(side_effect=RuntimeError("db"))
        db.has_auto_action = AsyncMock(return_value=False)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=7,
                message_id=900, reasons=["a"],
            )
        )
        assert result == "LIKE"
        client.forward_messages.assert_awaited_once_with(
            8525808108, 900, from_peer=1234060895
        )


class TestForwardCrossAccountIds:
    """Не пересылать владельцу id из ЧУЖОГО пространства аккаунта.

    У каждого аккаунта (dvai/dvai_2) свои ``telegram_message_id`` в одном чате
    Leo. Профиль может быть замечен двумя аккаунтами, и ``profile_messages``
    накапливает id обоих. Пересылка чужого id резолвится Telethon'ом в
    посторонние сообщения (прод-баг 2026-10-19: переслало чужие переписки).
    Поэтому id фильтруются по ``account_session`` текущего аккаунта-исполнителя.
    """

    def test_filters_ids_from_other_account(self) -> None:
        client = make_client()
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=[
            {"telegram_message_id": 739500, "account_session": "dvai"},
            {"telegram_message_id": 30297, "account_session": "dvai_2"},
            {"telegram_message_id": 30298, "account_session": "dvai_2"},
        ])
        db.has_auto_action = AsyncMock(return_value=False)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
            account_session="dvai",
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=7,
                message_id=739500, reasons=["ok"],
            )
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, 739500, from_peer=1234060895
        )

    def test_all_foreign_ids_fall_back_to_current_card(self) -> None:
        """Все id — из чужого аккаунта → пересылаем только текущую карточку."""
        client = make_client()
        db = self.make_db([{"telegram_message_id": 30297, "account_session": "dvai_2"}])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
            account_session="dvai",
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=7,
                message_id=739500, reasons=["ok"],
            )
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, 739500, from_peer=1234060895
        )

    def make_db(self, rows: list[dict]) -> AsyncMock:
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=rows)
        db.has_auto_action = AsyncMock(return_value=False)
        return db

    def test_empty_session_rows_kept(self) -> None:
        """Строки без сессии (legacy) не отбрасываются."""
        client = make_client()
        db = self.make_db([
            {"telegram_message_id": 901},
            {"telegram_message_id": 902, "account_session": "dvai"},
        ])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
            account_session="dvai",
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=7, message_id=900, reasons=["ok"])
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, [901, 902, 900], from_peer=1234060895
        )

    def test_no_session_configured_keeps_all(self) -> None:
        """Без настроенной сессии фильтрация не применяется (legacy)."""
        client = make_client()
        db = self.make_db([
            {"telegram_message_id": 901, "account_session": "dvai_2"},
            {"telegram_message_id": 902, "account_session": "dvai"},
        ])
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
            account_session="",
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=7, message_id=900, reasons=["ok"])
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, [901, 902, 900], from_peer=1234060895
        )


class TestNoDuplicateNotify:
    """Повторная карточка той же личности не дублирует уведомление владельцу.

    Реакция (❤️/👎) шлётся Leo на КАЖДУЮ карточку (лента не замирает), но
    пересылка владельцу выполняется только для ПЕРВОГО авто-действия профиля.
    Иначе повтор одной анкеты заваливал владельца пересылками всей истории.
    """

    def test_dislike_repeat_skips_notify_but_sends_reaction(self) -> None:
        """DISLIKE на повторной карточке → 👎 уходит, пересылка пропущена."""
        client = make_client()
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=[{"telegram_message_id": 500}])
        db.has_auto_action = AsyncMock(return_value=True)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.DISLIKE, profile_id=7,
                message_id=500, reasons=["HARD_NEGATIVE:smoking:курю"],
            )
        )
        assert result == "DISLIKE"
        # Реакция в Leo отправлена, пересылка владельцу — нет.
        client.send_message.assert_awaited_once()
        client.forward_messages.assert_not_awaited()

    def test_review_repeat_skips_notify(self) -> None:
        """REVIEW на повторной карточке → уведомление «нужное действие» не шлётся."""
        client = make_client()
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=[{"telegram_message_id": 501}])
        db.has_auto_action = AsyncMock(return_value=True)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.REVIEW, profile_id=7,
                message_id=501, reasons=["NO_FEATURES_FOUND"],
            )
        )
        assert result == "REVIEW"
        client.forward_messages.assert_not_awaited()
        client.send_message.assert_not_awaited()

    def test_first_action_notifies(self) -> None:
        """Первый контакт профиля → уведомление отправляется."""
        client = make_client()
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=[{"telegram_message_id": 502}])
        db.has_auto_action = AsyncMock(return_value=False)
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.DISLIKE, profile_id=7,
                message_id=502, reasons=["ok"],
            )
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, 502, from_peer=1234060895
        )

    def test_db_error_falls_back_to_notify(self) -> None:
        """Ошибка has_auto_action в БД → уведомление всё равно шлётся (fail-open)."""
        client = make_client()
        db = MagicMock()
        db.get_profile_messages = AsyncMock(return_value=[{"telegram_message_id": 503}])
        db.has_auto_action = AsyncMock(side_effect=RuntimeError("db"))
        e = make_engine(
            client=client,
            config=make_auto_config(notify_chat_id=8525808108),
            db=db,
        )
        asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=7,
                message_id=503, reasons=["ok"],
            )
        )
        client.forward_messages.assert_awaited_once_with(
            8525808108, 503, from_peer=1234060895
        )


class TestLikeAndMessageChain:
    """Цепочка «Берем)» (LIKE_AND_MESSAGE, §30): ❤️ → 💌 → «Берем)».

    Только для информативных анкет; требует и ``like.enabled``, и
    ``like_message.enabled``; сообщение записывается как отдельное действие
    MESSAGE (независимая идемпотентность).
    """

    def _engine_with_msg(self, client=None, db=None, **cfg):
        return make_engine(
            client=client if client is not None else make_client(),
            config=make_auto_config(
                like_message_enabled=True,
                like_message_text="Берем)",
                **cfg,
            ),
            db=db,
        )

    def test_informative_like_sends_composer_button(self) -> None:
        """LIKE_AND_MESSAGE: сразу «💌 📹 🎤» БЕЗ ❤️ (сердечко не шлём)."""
        client = make_client()
        e = self._engine_with_msg(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        assert result == "LIKE"
        sent = [c.args[1] for c in client.send_message.call_args_list]
        assert sent == [MESSAGE_BUTTON_TEXT]
        assert len(e._pending_chains) == 1
        chain = e._pending_chains[100]
        assert chain["profile_id"] == 5
        # Ждём композер от Leo.
        assert chain["stage"] == "AWAIT_PROMPT"

    def test_button_text_is_full_button_row(self) -> None:
        """Кнопка композера = вся строка «💌 📹 🎤» (прод tm=722860)."""
        assert MESSAGE_BUTTON_TEXT == "💌 \U0001F4F9 \U0001F3A4"

    def test_composer_button_send_failure_drops_chain(self) -> None:
        """Кнопка не ушла → цепочку снимаем, действие не считается (GATE)."""
        client = make_client()
        e = self._engine_with_msg(client=client)
        client.send_message.side_effect = RuntimeError("telegram")
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        assert result == "GATE"
        assert e._pending_chains == {}

    def test_prompt_sends_text_and_records_message(self) -> None:
        client = make_client()
        db = MagicMock()
        db.record_auto_action = AsyncMock()
        e = self._engine_with_msg(client=client, db=db)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        client.send_message.reset_mock()
        loop.run_until_complete(
            e.step_pending("Отправь текст, видео или голосовое(до 15сек).", 1234060895)
        )
        args, _ = client.send_message.call_args
        assert args[1] == "Берем)"
        db.record_auto_action.assert_awaited_once_with(
            5, "MESSAGE", "LIKE", 1234060895, 100, message_text="Берем)"
        )
        # Цепочка завершена (удалена из pending).
        assert e._pending_chains == {}

    def test_full_chain_end_to_end(self) -> None:
        client = make_client()
        db = MagicMock()
        db.record_auto_action = AsyncMock()
        e = self._engine_with_msg(client=client, db=db)
        loop = asyncio.get_event_loop()
        sent: list[str] = []
        client.send_message.side_effect = lambda c, t: sent.append(t)
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        loop.run_until_complete(e.step_pending("Отправь текст, видео или голосовое.", 1234060895))
        assert sent == [MESSAGE_BUTTON_TEXT, "Берем)"]
        assert e._pending_chains == {}

    def test_prompt_marker_is_case_insensitive(self) -> None:
        """Leo может написать «отправь текст» с другим регистром."""
        client = make_client()
        db = MagicMock()
        db.record_auto_action = AsyncMock()
        e = self._engine_with_msg(client=client, db=db)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        client.send_message.reset_mock()
        loop.run_until_complete(e.step_pending("отправьте текст, видео", 1234060895))
        args, _ = client.send_message.call_args
        assert args[1] == "Берем)"

    def test_unrelated_text_does_not_advance(self) -> None:
        client = make_client()
        e = self._engine_with_msg(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        client.send_message.reset_mock()
        loop.run_until_complete(e.step_pending("Совсем другой текст", 1234060895))
        client.send_message.assert_not_called()
        assert e._pending_chains[100]["stage"] == "AWAIT_PROMPT"

    def test_message_wrong_chat_does_not_advance(self) -> None:
        client = make_client()
        e = self._engine_with_msg(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        client.send_message.reset_mock()
        loop.run_until_complete(e.step_pending("Отправь текст.", 999999))
        client.send_message.assert_not_called()

    def test_like_message_disabled_sends_nothing(self) -> None:
        """like_message выключен → голого ❤️ не остаётся, ничего не шлём."""
        client = make_client()
        e = make_engine(
            client=client,
            config=make_auto_config(like_message_enabled=False),
        )
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        assert result == "GATE"
        client.send_message.assert_not_called()
        assert e._pending_chains == {}

    def test_non_informative_like_also_sends_message(self) -> None:
        """Неинформативная анкета тоже получает цепочку «Берем)» (LIKE_ONLY удалён)."""
        client = make_client()
        e = self._engine_with_msg(client=client)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=False)
        )
        assert result == "LIKE"
        sent = [c.args[1] for c in client.send_message.call_args_list]
        assert sent == [MESSAGE_BUTTON_TEXT]
        assert 100 in e._pending_chains

    def test_message_db_error_does_not_break(self) -> None:
        """Ошибка записи MESSAGE в БД → текст уже отправлен, действие не падает."""
        client = make_client()
        db = MagicMock()
        db.record_auto_action = AsyncMock(side_effect=RuntimeError("db"))
        e = self._engine_with_msg(client=client, db=db)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        loop.run_until_complete(e.step_pending("Отправь текст.", 1234060895))
        # «Берем)» всё равно ушло, цепочка завершена.
        assert e._pending_chains == {}

    def test_composer_text_bypasses_rate_limit(self) -> None:
        """Текст в композер уходит сразу, не дожидаясь interval_sec.

        Регрессия: общий rate-limit (10 с) успевал вставить между лайком и
        сообщением «👎» на следующую карточку → Leo «Сообщение слишком
        короткое».
        """
        client = make_client()
        e = self._engine_with_msg(client=client, interval_sec=3.0)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        client.send_message.reset_mock()
        start = time.time()
        loop.run_until_complete(
            e.step_pending("Отправь текст, видео или голосовое.", 1234060895)
        )
        assert time.time() - start < 1.0
        args, _ = client.send_message.call_args
        assert args[1] == "Берем)"

    def test_reaction_deferred_while_composer_open(self) -> None:
        """Пока композер открыт, «👎» на новую карточку НЕ отправляется."""
        client = make_client()
        db = MagicMock()
        db.record_auto_action = AsyncMock()
        e = self._engine_with_msg(client=client, db=db)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        client.send_message.reset_mock()
        # Следующая карточка пришла, пока ждём композер.
        result = loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=6, message_id=101)
        )
        assert result == "DEFERRED"
        client.send_message.assert_not_called()
        assert e._deferred is not None

        # Leo открыл композер → сначала текст, потом отложенный «👎».
        loop.run_until_complete(
            e.step_pending("Отправь текст, видео или голосовое.", 1234060895)
        )
        sent = [c.args[1] for c in client.send_message.call_args_list]
        assert sent[0] == "Берем)"
        assert DISLIKE_TEXT in sent
        assert e._deferred is None
        # Отложенное действие записано в БД (collector его не писал).
        db.record_auto_action.assert_any_await(
            6, "DISLIKE", "DISLIKE", 1234060895, 101
        )

    def test_deferred_reaction_keeps_latest_card(self) -> None:
        """Leo показывает одну карточку — откладываем последнюю."""
        client = make_client()
        e = self._engine_with_msg(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=6, message_id=101)
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=7, message_id=102)
        )
        assert e._deferred is not None
        assert e._deferred["message_id"] == 102
        assert e._deferred["profile_id"] == 7

    def test_stale_chain_dropped_and_reaction_flushed(self, monkeypatch) -> None:
        """Leo не ответил на кнопку композера — цепочка снимается, лента идёт."""
        monkeypatch.setattr("collectors.auto_action._COMPOSER_WAIT_SEC", 0.01)
        client = make_client()
        e = self._engine_with_msg(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=6, message_id=101)
        )
        assert e._deferred is not None
        # Имитируем простой: цепочка висит дольше таймаута.
        e._pending_chains[100]["opened_at"] = time.time() - 999
        loop.run_until_complete(e._flush_after_timeout())
        assert e._pending_chains == {}
        sent = [c.args[1] for c in client.send_message.call_args_list]
        assert DISLIKE_TEXT in sent
        assert e._deferred is None

    def test_deferred_kept_while_composer_still_open(self, monkeypatch) -> None:
        """Не сбрасываем отсрочку, пока композер реально открыт."""
        monkeypatch.setattr("collectors.auto_action._COMPOSER_WAIT_SEC", 0.01)
        client = make_client()
        e = self._engine_with_msg(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=6, message_id=101)
        )
        e._pending_chains[100]["opened_at"] = time.time() + 60
        loop.run_until_complete(e._flush_after_timeout())
        assert e._pending_chains != {}
        assert e._deferred is not None
        client.send_message.reset_mock()
        client.send_message.assert_not_called()

    def test_deferred_flush_skipped_when_disabled(self, monkeypatch) -> None:
        """OBSERVE/выключенные авто-действия: отложенное не отправляется."""
        monkeypatch.setattr("collectors.auto_action._COMPOSER_WAIT_SEC", 0.01)
        client = make_client()
        e = self._engine_with_msg(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, profile_id=5, message_id=100, informative=True)
        )
        loop.run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=6, message_id=101)
        )
        e.mode = Mode.OBSERVE
        e._pending_chains[100]["opened_at"] = time.time() - 999
        loop.run_until_complete(e._flush_after_timeout())
        assert e._deferred is not None
        client.send_message.reset_mock()
        client.send_message.assert_not_called()


class TestAutoActionLikeLimit:
    """Дневной лимит ❤️ у Leo («Слишком много ❤️ за сегодня»).

    Лайки исчерпаны до ближайших 07:00: ❤️ (и цепочка «Берем)») не шлются, а
    👎 — шлются (иначе лента Leo замирает). Состояние хранится в app_state и
    переживает рестарт; владелец уведомляется один раз на переходе.
    """

    @staticmethod
    def _make_db(state: str | None = None) -> MagicMock:
        db = MagicMock()
        db.get_state = AsyncMock(return_value=state)
        db.set_state = AsyncMock()
        db.delete_state = AsyncMock()
        return db

    def test_limit_key_is_per_account(self) -> None:
        """Лимит хранится на аккаунт: dvai_2 исчерпан — dvai нет."""
        db = self._make_db(None)
        e = make_engine(db=db, account_session="dvai_2")
        asyncio.get_event_loop().run_until_complete(e.mark_likes_exhausted())
        assert db.set_state.await_args.args[0] == f"{LIKE_LIMIT_STATE_KEY}:dvai_2"

    def test_other_account_ignores_foreign_limit(self) -> None:
        """Регресс (прод 2026-10-21): лайки на dvai не шли, потому что лимит
        dvai_2 был общим ключом на оба аккаунта."""
        states = {f"{LIKE_LIMIT_STATE_KEY}:dvai_2": str(time.time() + 3600)}
        db = self._make_db()
        db.get_state = AsyncMock(side_effect=lambda k: states.get(k))
        client = make_client()
        e = make_engine(client=client, db=db, account_session="dvai_2")
        loop = asyncio.get_event_loop()
        assert loop.run_until_complete(
            e.maybe_act(AIDecision.LIKE, message_id=900, informative=True)
        ) == "LIKE_LIMIT"

        other = make_engine(client=make_client(), db=db, account_session="dvai")
        assert loop.run_until_complete(
            other.maybe_act(AIDecision.LIKE, message_id=901, informative=True)
        ) == "LIKE"

    def test_like_limit_blocks_like(self) -> None:
        db = self._make_db(str(time.time() + 3600))
        client = make_client()
        e = make_engine(client=client, db=db)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=1, message_id=900, informative=True
            )
        )
        assert result == "LIKE_LIMIT"
        client.send_message.assert_not_called()

    def test_like_limit_allows_dislike(self) -> None:
        db = self._make_db(str(time.time() + 3600))
        client = make_client()
        e = make_engine(client=client, db=db)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.DISLIKE, profile_id=1, message_id=900)
        )
        assert result == "DISLIKE"
        texts = [c.args[1] for c in client.send_message.call_args_list]
        assert DISLIKE_TEXT in texts

    def test_expired_limit_does_not_block(self) -> None:
        db = self._make_db(str(time.time() - 10))
        client = make_client()
        e = make_engine(client=client, db=db)
        result = asyncio.get_event_loop().run_until_complete(
            e.maybe_act(AIDecision.LIKE, message_id=900, informative=True)
        )
        assert result == "LIKE"

    def test_mark_persists_and_reports(self) -> None:
        db = self._make_db(None)
        e = make_engine(db=db)
        asyncio.get_event_loop().run_until_complete(e.mark_likes_exhausted())
        assert e.likes_exhausted() is True
        db.set_state.assert_awaited_once()
        key, value = db.set_state.await_args.args
        assert key == LIKE_LIMIT_STATE_KEY
        assert float(value) > time.time()

    def test_compute_reset_before_and_after_7am(self) -> None:
        # 03:00 локально → сброс в 07:00 того же дня.
        d = datetime(2026, 10, 11, 3, 0, 0)
        reset = AutoActionEngine._compute_like_limit_reset(d.timestamp())
        assert datetime.fromtimestamp(reset) == d.replace(
            hour=7, minute=0, second=0, microsecond=0
        )
        # 20:00 локально → сброс в 07:00 следующего дня.
        d2 = datetime(2026, 10, 11, 20, 0, 0)
        reset2 = AutoActionEngine._compute_like_limit_reset(d2.timestamp())
        assert datetime.fromtimestamp(reset2) == d2.replace(
            hour=7, minute=0, second=0, microsecond=0
        ) + timedelta(days=1)

    def test_handle_rejection_notifies_once(self) -> None:
        client = make_client()
        e = make_engine(
            client=client, config=make_auto_config(notify_chat_id=8525808108)
        )
        loop = asyncio.get_event_loop()
        loop.run_until_complete(e.handle_like_rejection(1234060895))
        loop.run_until_complete(e.handle_like_rejection(1234060895))
        assert client.send_message.call_count == 1
        text = client.send_message.call_args.args[1]
        assert "лимит" in text.lower()

    def test_handle_rejection_aborts_chain(self) -> None:
        client = make_client()
        e = make_engine(client=client)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(
            e.maybe_act(
                AIDecision.LIKE, profile_id=1, message_id=900, informative=True
            )
        )
        assert e._pending_chains.get(900) is not None
        loop.run_until_complete(e.handle_like_rejection(1234060895))
        assert e._pending_chains == {}
