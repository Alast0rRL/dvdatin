"""Проверка фильтра поиска на сайте (localStorage['storage_v2'].user.searchParams)."""

from services.nekto.age_gate import MIN_AGE


def _adult_range(value):
    if not isinstance(value, str):
        return False
    parts = value.split(",")
    if len(parts) != 2:
        return False
    try:
        low, high = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return MIN_AGE <= low <= high


def check_search_params(params):
    """Вернуть (ok, причина по-русски). Всё непонятное считается небезопасным."""
    if not isinstance(params, dict):
        return False, "Не удалось прочитать фильтр поиска."
    topic = params.get("topic")
    if topic not in ("talk", "adult"):
        return False, "Выбрана неподдерживаемая тема поиска."
    if params.get("mySex") not in ("M", "F"):
        return False, "Не выбран ваш пол."
    my_age = params.get("myAge")
    if not isinstance(my_age, dict) or not _adult_range(my_age.get(topic)):
        return False, "Ваш возраст в фильтре не указан как 18+."
    wish = params.get("wishAges")
    ages = wish.get(topic) if isinstance(wish, dict) else None
    if not isinstance(ages, list) or not ages:
        return False, "Возраст собеседника не выбран (значит, любой)."
    if not all(_adult_range(a) for a in ages):
        return False, "В возрасте собеседника есть младше 18."
    return True, "Фильтр 18+ выставлен."
