# Чистые правила сценария знакомства: разбор ответа и выбор шага без Telegram.

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from services import match_script_rules as R


class TestNormalize:
    def test_lowercase_collapses_spaces_and_strips(self) -> None:
        assert R.normalize("  Привет   МИР\n\t!  ") == "привет мир !"

    def test_empty_text_stays_empty(self) -> None:
        assert R.normalize("") == ""
        assert R.normalize("   ") == ""


class TestClassify:
    @pytest.mark.parametrize(
        ("text", "kind"),
        [
            ("не пиши мне больше", R.GO_AWAY),
            ("у меня есть парень", R.GO_AWAY),
            ("иди нахуй", R.RUDE),
            ("ты дебил", R.RUDE),
            ("ты бот?", R.ASKS_BOT),
            ("это нейросеть?", R.ASKS_BOT),
            ("а твою анкету можно?", R.ASKS_YOUR_CARD),
            ("скинь свою фотку", R.ASKS_YOUR_CARD),
            ("что значит берём?", R.ASKS_TAKING),
            ("куда берёшь?", R.ASKS_TAKING),
            ("я не дамочка", R.NOT_DAMOCHKA),
            ("какая я тебе дамочка", R.NOT_DAMOCHKA),
            ("много с кем общаешься", R.ASKS_TOO_MANY),
            ("помечаешь чтоб не забыть", R.ASKS_TOO_MANY),
            ("зачем закрепил?", R.ASKS_PIN),
            ("почему ты это скинул?", R.ASKS_PIN),
            ("мы знакомы?", R.ASKS_KNOW),
            ("кто ты?", R.ASKS_KNOW),
            ("что это?", R.ASKS_WHAT),
            ("зачем?", R.ASKS_WHAT),
            ("о чём?", R.ABOUT_WHAT),
            ("что именно?", R.ABOUT_WHAT),
            ("ну вы любите розы?", R.HER_QUESTION),
            ("тебе нравится кофе?", R.HER_QUESTION),
            ("ага это я", R.RECOGNIZED),
            ("моя анкетка", R.RECOGNIZED),
            ("", R.GREETING),
            ("привет!", R.GREETING),
            ("😊", R.GREETING),
            ("и?", R.AND_SO),
            ("Моя анкета в дв, и?", R.AND_SO),
            ("учусь в меде", R.OTHER),
            ("сегодня гуляла", R.OTHER),
        ],
    )
    def test_rule_tables(self, text: str, kind: str) -> None:
        assert R.classify(text) == kind

    def test_recognition_only_without_question_mark(self) -> None:
        assert R.classify("это я да") == R.RECOGNIZED
        assert R.classify("это я?") == R.ASKS_WHAT
        assert R.classify("моя анкета?") == R.ASKS_WHAT

    def test_this_is_your_card_is_not_a_request_for_his_card(self) -> None:
        assert R.classify("это твоя анкета?") == R.HER_QUESTION

    def test_bare_question_is_a_short_clarification(self) -> None:
        assert R.classify("?") == R.ABOUT_WHAT
        assert R.classify("а че?") == R.ABOUT_WHAT


class TestPriority:
    def test_stop_kinds_are_most_important(self) -> None:
        assert R.priority(R.GO_AWAY) == 7
        assert R.priority(R.RUDE) == 7
        assert R.priority(R.ASKS_BOT) == 6

    def test_pin_beats_generic_question(self) -> None:
        assert R.priority(R.ASKS_PIN) > R.priority(R.ASKS_WHAT)
        assert R.priority(R.ASKS_KNOW) > R.priority(R.HER_QUESTION)

    def test_greeting_and_recognition_are_weakest(self) -> None:
        assert R.priority(R.GREETING) == 0
        assert R.priority(R.RECOGNIZED) == 0
        assert R.priority("неизвестный_вид") == 0


class TestStrongest:
    @pytest.mark.parametrize(
        ("kinds", "expected"),
        [
            ([], R.GREETING),
            ([R.GREETING, R.ASKS_WHAT], R.ASKS_WHAT),
            ([R.ASKS_PIN, R.ASKS_KNOW], R.ASKS_PIN),
            ([R.HER_QUESTION, R.ASKS_TAKING], R.ASKS_TAKING),
            ([R.GO_AWAY, R.ASKS_BOT], R.GO_AWAY),
            ([R.ASKS_WHAT, R.ABOUT_WHAT], R.ABOUT_WHAT),
            ([R.GREETING, R.RECOGNIZED], R.RECOGNIZED),
        ],
    )
    def test_most_important_kind_wins_ties_take_last(self, kinds: list[str], expected: str) -> None:
        assert R.strongest(kinds) == expected


class TestDecideSilence:
    @pytest.mark.parametrize(
        ("step", "expected"),
        [
            (R.AFTER_PIN, ("tell_me", R.TELL_ME)),
            (R.WAIT_MORE, ("tell_me", R.TELL_ME)),
            (R.TELL_ME, ("wake_up", R.WAKE_UP)),
            (R.WAKE_UP, (None, R.STOPPED)),
            (R.HANDOFF, (None, R.STOPPED)),
        ],
    )
    def test_silence_step(self, step: str, expected: tuple[str | None, str]) -> None:
        assert R.decide_silence(step) == expected


class TestInHourWindow:
    @staticmethod
    def _at(hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 1, 1, hour, minute, tzinfo=timezone.utc)

    def test_non_positive_width_is_never_a_window(self) -> None:
        assert not R.in_hour_window(self._at(22), 22, 0, 0)
        assert not R.in_hour_window(self._at(22), 22, -1, 0)

    def test_whole_day_is_always_a_window(self) -> None:
        assert R.in_hour_window(self._at(3), 22, 24, 0)

    @pytest.mark.parametrize(
        ("hour", "inside"),
        [(21, False), (22, True), (23, True), (0, False), (1, False)],
    )
    def test_evening_window_boundaries(self, hour: int, inside: bool) -> None:
        assert R.in_hour_window(self._at(hour), 22, 2, 0) is inside

    @pytest.mark.parametrize(
        ("hour", "inside"),
        [(22, False), (23, True), (0, True), (1, False)],
    )
    def test_window_crossing_midnight(self, hour: int, inside: bool) -> None:
        assert R.in_hour_window(self._at(hour), 23, 2, 0) is inside

    def test_utc_offset_moves_local_hour(self) -> None:
        assert R.in_hour_window(self._at(1, 30), 4, 1, 3)
        assert not R.in_hour_window(self._at(1, 30), 4, 1, 0)
        assert R.in_hour_window(self._at(0, 45), 4, 1, 3.5)
