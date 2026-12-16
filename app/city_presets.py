# Пресеты городов: переключение бота между городами в один клик.

from __future__ import annotations

from copy import deepcopy
from typing import Any

CITY_PRESETS: dict[str, dict[str, Any]] = {
    "spb": {
        "title": "Санкт-Петербург",
        "allowed": ["Санкт-Петербург"],
        "nearby_km": 50,
        "utc_offset_hours": 3,
    },
    "nefteyugansk": {
        "title": "Нефтеюганск",
        "allowed": ["Нефтеюганск"],
        "nearby_km": 70,
        "utc_offset_hours": 5,
    },
}


def apply_city_preset(raw: dict[str, Any], key: str) -> dict[str, Any]:
    """Применяет городской пресет к сырому dict config.yaml.

    Меняет ``filters.city.allowed`` и ``filters.city.nearby_km``, а также
    рекурсивно проставляет ``utc_offset_hours`` в каждом месте, где этот ключ
    уже существует. Другие ключи не трогает. Мутирует и возвращает ``raw``.
    """
    preset = CITY_PRESETS.get(key)
    if preset is None:
        raise ValueError(f"Unknown city preset: {key!r}")

    filters = raw.setdefault("filters", {})
    if not isinstance(filters, dict):
        filters = {}
        raw["filters"] = filters
    city = filters.get("city")
    if not isinstance(city, dict):
        city = {}
        filters["city"] = city
    city["allowed"] = list(preset["allowed"])
    city["nearby_km"] = preset["nearby_km"]

    _set_existing_utc_offset(raw, preset["utc_offset_hours"])
    return raw


def _set_existing_utc_offset(node: Any, value: float | int) -> None:
    """Рекурсивно меняет все существующие ключи utc_offset_hours."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "utc_offset_hours":
                node[k] = value
            else:
                _set_existing_utc_offset(v, value)
    elif isinstance(node, list):
        for item in node:
            _set_existing_utc_offset(item, value)


def detect_city_preset(allowed: list[str]) -> str | None:
    """Возвращает ключ пресета, чей allowed совпадает со списком (без учёта порядка)."""
    wanted = sorted(allowed)
    for key, preset in CITY_PRESETS.items():
        if sorted(preset["allowed"]) == wanted:
            return key
    return None
