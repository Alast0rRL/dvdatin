# Нормализация городов: приведение вариантов написания к единому формату.

from __future__ import annotations

import re

_CITY_MAP: dict[str, str] = {
    "спб": "Санкт-Петербург",
    "спб.": "Санкт-Петербург",
    "питер": "Санкт-Петербург",
    "питер(": "Санкт-Петербург",
    "санкт петербург": "Санкт-Петербург",
    "санкт-петербург": "Санкт-Петербург",
    "saint petersburg": "Санкт-Петербург",
    "st. petersburg": "Санкт-Петербург",
    "st petersburg": "Санкт-Петербург",
    "нефтеюганск": "Нефтеюганск",
    "нефтеюганска": "Нефтеюганск",
    "нефтюганск": "Нефтеюганск",
    "нефтеюганк": "Нефтеюганск",
    "нюганск": "Нефтеюганск",
    "юганск": "Нефтеюганск",
    "nefteyugansk": "Нефтеюганск",
    "nefteiugansk": "Нефтеюганск",
    "surgut": "Сургут",
    "вартовск": "Нижневартовск",
    "nizhnevartovsk": "Нижневартовск",
    "ханты": "Ханты-Мансийск",
    "ханты мансийск": "Ханты-Мансийск",
    "ханты-мансийский": "Ханты-Мансийск",
    "khanty-mansiysk": "Ханты-Мансийск",
    "пыть ях": "Пыть-Ях",
    "пытьях": "Пыть-Ях",
}

_CANONICAL: tuple[str, ...] = (
    "Санкт-Петербург",
    "Нефтеюганск",
    "Сургут",
    "Нижневартовск",
    "Ханты-Мансийск",
    "Пыть-Ях",
    "Когалым",
    "Лангепас",
    "Мегион",
    "Нягань",
    "Урай",
    "Югорск",
    "Советский",
    "Радужный",
    "Покачи",
    "Лянтор",
    "Белоярский",
    "Пойковский",
    "Белый Яр",
)

# Unicode-варианты дефиса/тире -> ASCII "-"
_DASH_TRANS = str.maketrans(
    {
        "\u2010": "-",  # hyphen
        "\u2011": "-",  # non-breaking hyphen
        "\u2012": "-",  # figure dash
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2015": "-",  # horizontal bar
        "\u2212": "-",  # minus sign
    }
)

# Пробелы вокруг дефиса убираем: "санкт - петербург" -> "санкт-петербург"
_SPACE_AROUND_DASH = re.compile(r"\s*-\s*")


def normalize_city(raw: str) -> str:
    """Нормализует название города, включая северные города ХМАО.

    Устойчив к регистру, пробелам, Unicode-дефисам/тире и вариантам
    написания «Санкт-Петербург» и «Нефтеюганск». Неизвестные названия
    (в т.ч. районы/улицы) возвращаются без изменений — они не приравниваются
    к городу.

    Args:
        raw: Исходное название из анкеты.

    Returns:
        Нормализованное название или исходное, если не распознано.
    """
    normalized = raw.strip().lower()
    normalized = normalized.translate(_DASH_TRANS)
    normalized = _SPACE_AROUND_DASH.sub("-", normalized)
    normalized = normalized.rstrip(".")
    normalized = " ".join(normalized.split())

    for suffix in (" хмао-югра", " хмао", " югра"):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)].rstrip()
            break

    if normalized in _CITY_MAP:
        return _CITY_MAP[normalized]

    cleaned = normalized.replace("ё", "е")
    for canonical in _CANONICAL:
        if cleaned == canonical.lower().replace("ё", "е"):
            return canonical

    return raw.strip()
