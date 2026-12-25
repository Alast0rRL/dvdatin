# Unit-тесты DvinchikParser + CityNormalizer.
# Синтетические данные на основе реальных форматов Дайвинчика.

from __future__ import annotations

import pytest

from collectors.city_normalizer import normalize_city
from collectors.dvinchik_parser import DvinchikParser
from app.config import FiltersConfig
from models.raw import FilterResult, MessageType


@pytest.fixture
def parser() -> DvinchikParser:
    filters = FiltersConfig(
        age={"min": 18, "max": 19},
        city={"allowed": ["Санкт-Петербург"]},
    )
    return DvinchikParser(filters)


# ==================== CLASSIFY ====================

class TestClassify:
    """Тесты классификации сообщений."""

    @pytest.mark.parametrize("text", [
        "сашк, 19, спб – знаю любви не бывает",
        "Майя, 18, санкт петербург",
        "*)))^, 18, Санкт Петербург – В планах",
        "wimx, 18, Санкт-Петербург",
        "Анна, 19, Москва – Привет всем",
    ])
    def test_profiles(self, parser: DvinchikParser, text: str) -> None:
        assert parser.classify(text) == MessageType.PROFILE

    def test_match(self, parser: DvinchikParser) -> None:
        text = "Начинай общаться 👉 [Anna](https://t.me/anna123?ref=abc)"
        assert parser.classify(text) == MessageType.MATCH

    def test_service(self, parser: DvinchikParser) -> None:
        assert parser.classify("Вам поставили лайк!") == MessageType.SERVICE

    def test_promo_like_plural_not_service(self, parser: DvinchikParser) -> None:
        # Реальный промо Leo с кнопкой «Смотреть анкеты»: слово «лайкают»
        # не должно трактоваться как сервисный признак, иначе кнопка не
        # нажимается и лента застывает.
        text = (
            "Борюсь с эгоизмом, твоя анкета в Дайвинчике может больше 😉\n"
            "Заходи 👉 @Leomatchglobal 💗\n"
            "Научу делать профиль, который лайкают,\n"
            "и не попадать в бан 👌\n"
            "Следи за новостями 💗"
        )
        assert parser.classify(text) == MessageType.UNKNOWN

    def test_empty_is_service(self, parser: DvinchikParser) -> None:
        assert parser.classify("") == MessageType.SERVICE

    def test_media_only(self, parser: DvinchikParser) -> None:
        assert parser.classify("", has_media=True) == MessageType.MEDIA_ONLY

    def test_unknown(self, parser: DvinchikParser) -> None:
        assert parser.classify("Просто текст без формата") == MessageType.UNKNOWN

    def test_profile_without_description(self, parser: DvinchikParser) -> None:
        assert parser.classify("Майя, 18, санкт петербург") == MessageType.PROFILE


# ==================== PARSE PROFILE ====================

class TestParseProfile:
    """Тесты парсинга анкет на реальных данных."""

    def test_real_spb_short(self, parser: DvinchikParser) -> None:
        text = "сашк, 19, спб – знаю любви не бывает ты может заметил уже"
        p = parser.parse_profile(text)
        assert p.name == "сашк"
        assert p.age == 19
        assert p.raw_city == "спб"
        assert p.normalized_city == "Санкт-Петербург"
        assert "знаю любви" in p.description
        assert p.filter_result == FilterResult.FILTER_MATCH

    def test_real_no_description(self, parser: DvinchikParser) -> None:
        text = "Майя, 18, санкт петербург"
        p = parser.parse_profile(text)
        assert p.name == "Майя"
        assert p.age == 18
        assert p.raw_city == "санкт петербург"
        assert p.normalized_city == "Санкт-Петербург"
        assert p.description == ""
        assert p.filter_result == FilterResult.FILTER_MATCH

    def test_real_special_chars_name(self, parser: DvinchikParser) -> None:
        text = "*)))^, 18, Санкт Петербург – В планах через год ебнуть в спб"
        p = parser.parse_profile(text)
        assert p.name == "*)))^"
        assert p.age == 18
        assert p.raw_city == "Санкт Петербург"
        assert p.normalized_city == "Санкт-Петербург"

    def test_decor_prefix_with_comma(self, parser: DvinchikParser) -> None:
        """Leo шлёт анкеты с декор-префиксом, в котором есть запятая."""
        text = "\U0001A663, \u2014 \u2654, 18, Санкт-Петербург – мы расстались"
        p = parser.parse_profile(text)
        assert p.age == 18
        assert p.normalized_city == "Санкт-Петербург"
        assert "расстались" in p.description
        assert parser.classify(text) == MessageType.PROFILE

    @pytest.mark.parametrize("text, raw_city", [
        ("lizzzkkaaa, 19, Санкт-Петербург, Мурино", "Санкт-Петербург, Мурино"),
        ("алинка, 18, спб, ладожская", "спб, ладожская"),
    ])
    def test_city_with_district_is_profile(
        self, parser: DvinchikParser, text: str, raw_city: str
    ) -> None:
        """Прод 2026-11-02: «город, район» уходил в UNKNOWN — лента вставала."""
        assert parser.classify(text) == MessageType.PROFILE
        p = parser.parse_profile(text)
        assert p.raw_city == raw_city
        assert p.normalized_city == "Санкт-Петербург"
        assert p.description == ""
        assert p.filter_result == FilterResult.FILTER_MATCH

    @pytest.mark.parametrize("header", [
        "Кому-то понравилась твоя анкета:",
        "Кому-то понравилась твоя анкета (и ещё 2):",
    ])
    def test_liked_you_header_is_profile(
        self, parser: DvinchikParser, header: str
    ) -> None:
        """После «Показать» анкета приходит с шапкой — это PROFILE, имя без шапки."""
        text = f"{header}\n\nКатя, 18, Санкт-Петербург – люблю котов"
        assert parser.classify(text) == MessageType.PROFILE
        p = parser.parse_profile(text)
        assert p.name == "Катя"
        assert p.age == 18
        assert p.description == "люблю котов"

    def test_liked_notice_is_not_profile(self, parser: DvinchikParser) -> None:
        """Уведомление «…посмотрим кто это» (без двоеточия) — не анкета."""
        text = "Кому-то понравилась твоя анкета! Заканчивай с вопросом выше и посмотрим кто это"
        assert parser.classify(text) != MessageType.PROFILE

    def test_city_with_district_and_description(self, parser: DvinchikParser) -> None:
        text = "Аня, 18, спб, Девяткино – люблю котиков, чай и книги"
        p = parser.parse_profile(text)
        assert p.name == "Аня"
        assert p.raw_city == "спб, Девяткино"
        assert p.normalized_city == "Санкт-Петербург"
        assert p.description == "люблю котиков, чай и книги"

    def test_real_simple_name(self, parser: DvinchikParser) -> None:
        text = "wimx, 18, Санкт-Петербург"
        p = parser.parse_profile(text)
        assert p.name == "wimx"
        assert p.age == 18
        assert p.normalized_city == "Санкт-Петербург"
        assert p.description == ""

    def test_cyrillic_name(self, parser: DvinchikParser) -> None:
        text = "Анна, 19, Москва – Привет всем"
        p = parser.parse_profile(text)
        assert p.name == "Анна"
        assert p.normalized_city == "Москва"
        assert p.filter_result == FilterResult.FILTER_NOT_MATCH

    def test_wrong_age(self, parser: DvinchikParser) -> None:
        text = "Anna, 25, Санкт-Петербург – Привет"
        p = parser.parse_profile(text)
        assert p.filter_result == FilterResult.FILTER_NOT_MATCH

    def test_source_ids(self, parser: DvinchikParser) -> None:
        text = "wimx, 18, Санкт-Петербург"
        p = parser.parse_profile(text, source_message_id=123, source_chat_id=456)
        assert p.source_message_id == 123
        assert p.source_chat_id == 456

    def test_no_match_returns_description(self, parser: DvinchikParser) -> None:
        text = "Просто сообщение"
        p = parser.parse_profile(text)
        assert p.name == ""
        assert p.description == text


# ==================== PARSE MATCH ====================

class TestParseMatch:
    """Тесты парсинга матча."""

    def test_basic_match(self, parser: DvinchikParser) -> None:
        text = "Начинай общаться 👉 [Anna](https://t.me/anna123?ref=abc)"
        m = parser.parse_match(text)
        assert m is not None
        assert m.name == "Anna"
        assert m.telegram_username == "anna123"
        assert "t.me/anna123" in m.telegram_url

    def test_match_no_link(self, parser: DvinchikParser) -> None:
        assert parser.parse_match("Начинай общаться") is None

    def test_match_multiline(self, parser: DvinchikParser) -> None:
        text = (
            "Отлично! Надеюсь хорошо проведете время\n"
            "Начинай общаться 👉 [Anna](https://t.me/anna123?ref=x)"
        )
        m = parser.parse_match(text)
        assert m is not None
        assert m.name == "Anna"


# ==================== SERVICE ====================

class TestServiceMessages:
    """Тесты сервисных сообщений."""

    @pytest.mark.parametrize("text", [
        "Вам поставили лайк!",
        "У вас обоюдное совпадение!",
        "Напишите ей первым!",
    ])
    def test_service(self, parser: DvinchikParser, text: str) -> None:
        assert parser.classify(text) == MessageType.SERVICE


class TestLikeRejection:
    """Stage 8.5.1: отказ Leo в лайке из-за дневного лимита."""

    def test_real_leo_message(self, parser: DvinchikParser) -> None:
        # Реальный текст из raw_messages (msg 696780).
        text = "Слишком много ❤️ за сегодня.\n\nПерейди на Premium и получи больше ❤️!"
        assert parser.is_like_rejection(text)

    @pytest.mark.parametrize("text", [
        "Слишком много лайков за сегодня. Попробуй позже!",
        "Слишком много сообщений за сегодня. Вернись завтра!",
        "Лайки закончились на сегодня. Зайди позже!",
        "Дневной лимит лайков исчерпан.",
        "Слишком много 💌 сегодня!",
    ])
    def test_variants(self, parser: DvinchikParser, text: str) -> None:
        assert parser.is_like_rejection(text)

    @pytest.mark.parametrize("text", [
        "кристинка, 19, ханты-мансийск",
        "Я слишком общительна, но с незнакомцами немного стесняюсь",
        "Очень много хобби, закончила учёбу сейчас работаю",
        "Лайк отправлен, ждем ответа.",
        "Пришли свое расположение, чтобы продолжить",
        "«Продолжить смотреть анкеты»",
        "Активируй Premium, чтобы получать больше анкет",
        "Главное меню",
    ])
    def test_not_rejection(self, parser: DvinchikParser, text: str) -> None:
        # Анкеты/аккеты обычных сервисных сообщений не должны
        # трактоваться как отказ по лимиту.
        assert not parser.is_like_rejection(text)

    def test_empty(self, parser: DvinchikParser) -> None:
        assert not parser.is_like_rejection("")
        assert not parser.is_like_rejection(None)


# ==================== CITY NORMALIZATION ====================

class TestCityNormalization:
    """Тесты нормализации городов."""

    @pytest.mark.parametrize("raw,expected", [
        ("спб", "Санкт-Петербург"),
        ("СПб", "Санкт-Петербург"),
        ("спб.", "Санкт-Петербург"),
        ("санкт петербург", "Санкт-Петербург"),
        ("Санкт Петербург", "Санкт-Петербург"),
        ("Санкт-Петербург", "Санкт-Петербург"),
        ("Питер", "Санкт-Петербург"),
        ("питер", "Санкт-Петербург"),
        # пробелы вокруг дефиса
        ("санкт - петербург", "Санкт-Петербург"),
        ("Санкт – Петербург", "Санкт-Петербург"),
        # Unicode-дефисы/тире
        ("санкт–петербург", "Санкт-Петербург"),
        ("санкт—петербург", "Санкт-Петербург"),
    ])
    def test_spb_variants(self, raw: str, expected: str) -> None:
        assert normalize_city(raw) == expected

    def test_unknown_city(self) -> None:
        assert normalize_city("Москва") == "Москва"

    def test_unknown_district_not_mapped_to_city(self) -> None:
        # Район/улица не должен превращаться в город без явного правила.
        assert normalize_city("Проспект просвещения") == "Проспект просвещения"

    def test_whitespace(self) -> None:
        assert normalize_city("  спб  ") == "Санкт-Петербург"

    @pytest.mark.parametrize("raw,expected", [
        ("Нефтеюганск", "Нефтеюганск"),
        ("нефтеюганск", "Нефтеюганск"),
        ("НЮганск", "Нефтеюганск"),
        ("Юганск", "Нефтеюганск"),
        ("Nefteyugansk", "Нефтеюганск"),
        (" нефтеюганск. ", "Нефтеюганск"),
    ])
    def test_normalize_nefteyugansk(self, raw: str, expected: str) -> None:
        assert normalize_city(raw) == expected

    def test_nefteyugansk_does_not_affect_other_cities(self) -> None:
        assert normalize_city("Пыть-Ях") == "Пыть-Ях"
        assert normalize_city("спб") == "Санкт-Петербург"
        assert normalize_city("санкт-петербург") == "Санкт-Петербург"

    @pytest.mark.parametrize("raw,expected", [
        ("нижневартовск", "Нижневартовск"),
        ("Surgut", "Сургут"),
        ("ханты", "Ханты-Мансийск"),
        ("Ханты мансийск", "Ханты-Мансийск"),
        ("Ханты- Мансийск", "Ханты-Мансийск"),
        ("Ханты-Мансийский", "Ханты-Мансийск"),
        ("пыть ях", "Пыть-Ях"),
        ("Радужный хмао", "Радужный"),
        ("Белоярский хмао", "Белоярский"),
        ("урай", "Урай"),
        ("ХМАО", "ХМАО"),
        ("Посёлок половинка", "Посёлок половинка"),
    ])
    def test_normalize_north(self, raw: str, expected: str) -> None:
        assert normalize_city(raw) == expected


# ==================== MEDIA-ONLY ====================

class TestMediaOnly:
    """Тесты media-only сообщений."""

    def test_photo_no_text(self, parser: DvinchikParser) -> None:
        assert parser.classify("", has_media=True) == MessageType.MEDIA_ONLY

    def test_text_with_media(self, parser: DvinchikParser) -> None:
        assert parser.classify("Привет", has_media=True) == MessageType.PROFILE or \
               parser.classify("Привет", has_media=True) == MessageType.UNKNOWN

    def test_photo_with_text_profile(self, parser: DvinchikParser) -> None:
        text = "wimx, 18, Санкт-Петербург"
        assert parser.classify(text, has_media=True) == MessageType.PROFILE


# ==================== REGRESSION: msg.animation ====================

class TestMediaDetection:
    """Regression: _detect_media_type не должен падать."""

    def test_detect_media_type_photo(self) -> None:
        from collectors.dvinchik_collector import _detect_media_type
        from unittest.mock import MagicMock

        msg = MagicMock()
        msg.media = MagicMock(spec=type("MediaPhoto", (), {}))
        msg.media.__class__ = type("MediaPhoto", (), {})
        # Не должен упасть
        result = _detect_media_type(msg)
        assert isinstance(result, str)

    def test_detect_media_type_none(self) -> None:
        from collectors.dvinchik_collector import _detect_media_type
        from unittest.mock import MagicMock

        msg = MagicMock()
        msg.media = None
        assert _detect_media_type(msg) == ""

    def test_detect_media_type_no_media_attr(self) -> None:
        from collectors.dvinchik_collector import _detect_media_type

        class NoMedia:
            pass
        assert _detect_media_type(NoMedia()) == ""
