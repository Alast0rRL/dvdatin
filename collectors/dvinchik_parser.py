# Парсер сообщений Дайвинчика: классификация и извлечение данных.
# Разделён от Collector: Collector = получение, Parser = обработка.

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from loguru import logger

from collectors.city_normalizer import normalize_city
from services.underage import MIN_ADULT_AGE
from models.raw import FilterResult, MessageType, ParsedMatch, ParsedProfile

if TYPE_CHECKING:
    from app.config import FiltersConfig

# Паттерн анкеты: "Name, Age, City" с возможным описанием через разделитель
# Поддерживает: "сашк, 19, спб – описание", "Майя, 18, санкт петербург",
# "wimx, 18, Санкт-Петербург", "*)))^, 18, Санкт Петербург – ...",
# "ᡣ𐭩`,— Брюш .ᐟ.ᐟ, 18, СПб" (декор-префикс с запятой перед именем).
# Имя допускает любой набор символов без перевода строки (включая запятые
# в декоративном префиксе), лениво — возраст ищется по первой запятой после
# которой идёт число и город.
# Город может идти с районом/метро через запятую: «Санкт-Петербург, Мурино»,
# «спб, ладожская» (прод 2026-11-02: такие карточки уходили в UNKNOWN,
# реакции не было, и лента вставала на обоих аккаунтах).
PROFILE_RE = re.compile(
    r"^(?P<name>[^\n]+?),?\s*"
    r"(?P<age>\d{1,3}),\s*"
    r"(?P<city>[^\n,]+?(?:,\s*[^\n,]+?){0,2})"
    r"(?:\s+[–—]\s+(?P<desc>.+))?$",
    re.DOTALL,
)

# Шапка анкеты той, кто лайкнула первой: после «Показать» Leo присылает
# «Кому-то понравилась твоя анкета:\n\nКатя, 20, Москва – …» (бывает
# «(и ещё N)»). Строка с «понравил»/«заинтересовал», кончающаяся двоеточием,
# снимается перед PROFILE_RE — иначе карточка UNKNOWN и лента встаёт.
# Уведомление «…посмотрим кто это» (без двоеточия) — не анкета.
LIKED_HEADER_RE = re.compile(
    r"^[^\n]*(?:понравил|заинтересовал)[^\n]*:[ \t]*\n+",
    re.IGNORECASE,
)


def strip_liked_header(text: str) -> str:
    """Текст анкеты без шапки «Кому-то понравилась твоя анкета:»."""
    return LIKED_HEADER_RE.sub("", text, count=1)

# Паттерн MATCH: "[Name](https://t.me/username)" или, если у девушки нет
# @username, "[Name](tg://user?id=123)". Username — только настоящий
# (буква + 4..32 символа [A-Za-z0-9_]): ссылки-приглашения в каналы
# «t.me/+abc…» / «t.me/joinchat/…» из рекламных постов Leo — не матч
# (прод 2026-11-02: «лучший блог для мужчин» ушёл в MATCH и привет «каналу»).
MATCH_RE = re.compile(
    r"\[(?P<name>[^\]]+)\]\("
    r"(?:https?://t\.me/(?P<username>[A-Za-z][A-Za-z0-9_]{3,31})/?(?=[)?])"
    r"|tg://user\?id=(?P<user_id>\d+))",
)

#: Настоящий @username Telegram (как в ``MATCH_RE``).
USERNAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")


def is_valid_username(username: str | None) -> bool:
    """Похоже на настоящий @username, а не хэш приглашения «+abc…».

    До фикса MATCH_RE (2026-11-02) в ``match_responses`` попали хэши
    ссылок-приглашений из рекламы Leo — их не резолвим (вечная ошибка).
    """
    return bool(USERNAME_RE.fullmatch((username or "").lstrip("@")))

# Отказ Leo в лайке/сообщении из-за дневного лимита:
#   «Слишком много ❤️ за сегодня. / Перейди на Premium и получи больше ❤️!»
# Консервативные индикаторы: «слишком много» / «закончились» / «лимит» / «позже»
# в связке с предметом (❤️ / 💌 / лайк / сообщени). Реальная формулировка Leo —
# «слишком много ❤️ за сегодня», но покрываем и вероятные варианты («слишком много
# лайков за сегодня», «лайки закончились», «дневной лимит сообщений»).
REJECTION_AMOUNT_MARKERS = (
    "слишком много",
    "закончились",
    "лимит",
    "позже",
)
REJECTION_SUBJECT_MARKERS = (
    "❤",
    "💌",
    "лайк",
    "сообщени",
    "симпат",
)


class DvinchikParser:
    """Классификатор и парсер сообщений Дайвинчика."""

    def __init__(self, filters: FiltersConfig) -> None:
        self._filters = filters

    def classify(self, text: str, has_media: bool = False) -> MessageType:
        """Классифицирует сообщение по типу."""
        stripped = text.strip()

        if not stripped and has_media:
            return MessageType.MEDIA_ONLY

        if not stripped:
            return MessageType.SERVICE

        if PROFILE_RE.match(strip_liked_header(stripped)):
            return MessageType.PROFILE

        if MATCH_RE.search(stripped):
            return MessageType.MATCH

        if self._looks_like_service(stripped):
            return MessageType.SERVICE

        return MessageType.UNKNOWN

    def parse_profile(
        self,
        text: str,
        source_message_id: int = 0,
        source_chat_id: int = 0,
    ) -> ParsedProfile:
        """Извлекает данные анкеты из текста."""
        match = PROFILE_RE.match(strip_liked_header(text.strip()))
        if not match:
            return ParsedProfile(
                description=text,
                source_message_id=source_message_id,
                source_chat_id=source_chat_id,
            )

        name = match.group("name").strip()
        age = int(match.group("age"))
        raw_city = match.group("city").strip()
        description = (match.group("desc") or "").strip()
        # «Город, район» — фильтр сверяет только город (первую часть).
        normalized = normalize_city(raw_city.split(",", 1)[0])

        filter_result = self._check_filter(age, normalized)

        logger.info(
            f"Profile detected: name={name}, age={age}, "
            f"raw_city={raw_city}, normalized={normalized}"
        )

        return ParsedProfile(
            name=name,
            age=age,
            raw_city=raw_city,
            normalized_city=normalized,
            description=description,
            filter_result=filter_result,
            source_message_id=source_message_id,
            source_chat_id=source_chat_id,
        )

    def parse_match(self, text: str) -> ParsedMatch | None:
        """Извлекает данные из сообщения о взаимном лайке."""
        match = MATCH_RE.search(text)
        if not match:
            return None

        name = match.group("name").strip()
        username = (match.group("username") or "").strip()
        user_id = int(match.group("user_id") or 0)
        url = f"https://t.me/{username}" if username else f"tg://user?id={user_id}"

        logger.info(
            f"Match detected: name={name}, username={username or '-'}, "
            f"user_id={user_id or '-'}"
        )

        return ParsedMatch(
            name=name,
            telegram_username=username,
            telegram_url=url,
            telegram_user_id=user_id,
        )

    def _check_filter(self, age: int, city: str) -> FilterResult:
        """Проверяет анкету по фильтрам (только информационно)."""
        if (
            max(self._filters.age_min, MIN_ADULT_AGE) <= age <= self._filters.age_max
            and city in self._filters.city_allowed
        ):
            return FilterResult.FILTER_MATCH
        return FilterResult.FILTER_NOT_MATCH

    # Слова, которые должны матчиться границей слова: «лайк» в «лайкают»/
    # «лайкать» (промо-тексты Leo «профиль, который лайкают») не является
    # сервисным признаком. Остальные — срезы основ (совпадени/обоюдн).
    _SERVICE_WORDS = re.compile(
        r"\b(лайк|нравится|мэтч|начинай|напишите)\b"
        r"|совпадени|обоюдн|написать"
    )

    def _looks_like_service(self, text: str) -> bool:
        """Эвристика для сервисных сообщений."""
        return bool(self._SERVICE_WORDS.search(text.lower()))

    def is_like_rejection(self, text: str | None) -> bool:
        """Отклонил ли Leo лайк/сообщение из-за лимита.

        True для сообщений вида «Слишком много ❤️ за сегодня. Перейди на Premium
        и получи больше ❤️!» и вероятных вариантов (дневной лимит лайков/
        сообщений). Требуется одновременный признак «нет лимита» И «предмета» —
        описания анкет («слишком общительна», «много хобби») не срабатывают,
        равно как и обычные капчи/меню.
        """
        if not text:
            return False
        lower = text.lower()
        has_amount = any(m in lower for m in REJECTION_AMOUNT_MARKERS)
        if not has_amount:
            return False
        return any(m in lower for m in REJECTION_SUBJECT_MARKERS)
