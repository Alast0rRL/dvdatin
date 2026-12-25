# Признаки возраста младше 18 в тексте (анкета Leo, её сообщения в личке).
# Telegram-free, без LLM: только regex. Бот работает только с 18+ (владелец,
# 2026-12-26): анкета или переписка, где названо меньше 18, — отказ / бот молчит.
from __future__ import annotations

import re

#: Нижняя граница возраста: ниже не ставится ни в конфиге, ни на сайте.
MIN_ADULT_AGE: int = 18

_MINOR_AGES = r"(1[0-7])"

_PATTERNS: list[re.Pattern[str]] = [
    # «мне 16», «мне уже 17», «мне всего 15»
    re.compile(
        r"\bмне\s+(?:уже\s+|всего\s+|только\s+|сейчас\s+|почти\s+)?"
        + _MINOR_AGES + r"(?!\d)"
    ),
    # «16 лет», «17 годиков», «15 год»
    re.compile(r"(?<!\d)" + _MINOR_AGES + r"\s*(?:лет|годик\w*|год\b|г\.?(?=\s|$))"),
    # «возраст 16», «исполнилось 17», «стукнуло 16»
    re.compile(
        r"\b(?:возраст|исполнилось|стукнуло)\s+(?:у\s+меня\s+)?"
        + _MINOR_AGES + r"(?!\d)"
    ),
    # «18 будет / исполнится», «скоро 18»
    re.compile(r"(?<!\d)18\s+(?:будет|исполнится|исп\.)"),
    re.compile(r"\b(?:скоро|почти)\s+18(?!\d)"),
    # «в 10 классе», «9 класс», «учусь в 11-м классе»
    re.compile(r"(?<!\d)(?:[1-9]|1[01])\s*(?:-?[ыиом]?[йм]\s+)?класс(?!н)"),
]

#: «закончила 11 класс», «после 9 класса» — уже не школьница.
_FINISHED = re.compile(r"(?:за|о)кончил\w*|после|выпустил\w*|выпускни\w*")


def normalize(text: str) -> str:
    """Нижний регистр, «ё» → «е», схлопнутые пробелы."""
    return re.sub(r"\s+", " ", (text or "").lower().replace("ё", "е")).strip()


def minor_evidence(text: str) -> str | None:
    """Фрагмент текста, где назван возраст младше 18, или None."""
    norm = normalize(text)
    if not norm:
        return None
    for pattern in _PATTERNS:
        for match in pattern.finditer(norm):
            if "класс" in match.group(0):
                before = norm[max(0, match.start() - 25):match.start()]
                if _FINISHED.search(before):
                    continue
            return match.group(0)
    return None


def mentions_minor(text: str) -> bool:
    """True — в тексте назван возраст младше 18."""
    return minor_evidence(text) is not None
