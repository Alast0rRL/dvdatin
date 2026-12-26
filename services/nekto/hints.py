"""Ядро подсказчика: сообщения + профиль -> состояние и варианты ответа.

Без браузера, сети и файлов: один и тот же модуль для панели (assistant.py) и для
сайта. Ничего не отправляет. Переписку не хранит: вердикт строится заново из всех
переданных сообщений, поэтому передавать нужно весь чат с начала.
"""

from services.nekto.age_gate import BLOCKED, MIN_AGE, AgeGate
from services.nekto.suggestions import suggest

MINOR_REASON = "Назван возраст младше 18."
PROFILE_REASON = "В профиле не указан ваш возраст 18+."


def _text(value):
    return value.strip() or None if isinstance(value, str) else None


def _texts(value):
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def hints(messages, profile, minor_check=None):
    """messages: [{"own": bool, "text": str}] весь чат по порядку.
    profile: {"age": int, "name", "city", "music": [], "interests": []}.
    minor_check(text) -> bool: дополнительный запрет (в DvAI это
    services.underage.mentions_minor); он только добавляет блокировки.
    Возвращает {"state": "UNKNOWN"|"ADULT"|"BLOCKED", "reason": str, "options": [str]}.
    """
    age = profile.get("age")
    if type(age) is not int or age < MIN_AGE:
        return {"state": BLOCKED, "reason": PROFILE_REASON, "options": []}

    gate = AgeGate()
    last_partner = ""
    for message in messages:
        if message["own"]:
            gate.feed_own(message["text"])
        else:
            gate.feed_partner(message["text"])
            if minor_check and minor_check(message["text"]):
                gate.block(MINOR_REASON)
            last_partner = message["text"]

    options = suggest(gate, last_partner, age, _text(profile.get("name")), _text(profile.get("city")),
                      _texts(profile.get("music")), _texts(profile.get("interests")))
    return {"state": gate.state, "reason": gate.reason, "options": options}
