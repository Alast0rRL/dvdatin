"""Что показать на вкладке «Некто» и можно ли отправлять (без Flask и браузера).

Правила (только 18+):
* без профиля владельца с возрастом 18+ — подсказок нет, отправки нет;
* без фильтра 18+ на сайте Некто (свой возраст и возраст собеседника) —
  подсказок нет, отправки нет;
* собеседница назвала возраст младше 18 или уклоняется — чат заблокирован до
  конца: подсказок нет, отправки нет (проверка AGM + services.underage).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from services.nekto.age_gate import BLOCKED, MIN_AGE
from services.nekto.hints import hints
from services.nekto.site_filter import check_search_params
from services.underage import mentions_minor

MAX_TEXT = 1000


def _clean_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()][:10]


def normalize_profile(raw: Any) -> dict[str, Any] | None:
    """Профиль владельца или None, если нет возраста 18+."""
    if not isinstance(raw, dict):
        return None
    age = raw.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        age = int(age.strip())
    if type(age) is not int or age < MIN_AGE or age > 100:
        return None

    def text(key: str) -> str | None:
        v = raw.get(key)
        return v.strip()[:60] or None if isinstance(v, str) else None

    return {
        "age": age, "name": text("name"), "city": text("city"),
        "music": _clean_list(raw.get("music")),
        "interests": _clean_list(raw.get("interests")),
    }


def load_profile(path: Path) -> dict[str, Any] | None:
    try:
        return normalize_profile(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError):
        return None


def save_profile(path: Path, raw: Any) -> dict[str, Any] | None:
    """Сохраняет профиль (вне git); None — возраст не 18+, ничего не записано."""
    profile = normalize_profile(raw)
    if profile is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    return profile


def build_view(snap: Any, profile: dict[str, Any] | None) -> dict[str, Any]:
    """Снимок браузера + профиль → данные для страницы."""
    view: dict[str, Any] = {
        "running": bool(snap.running), "starting": bool(snap.starting),
        "error": snap.error or "", "open": False, "ended": bool(snap.ended),
        "filter_ok": False, "filter_reason": "", "state": "",
        "reason": "", "options": [], "messages": [], "can_send": False,
        "profile_ok": profile is not None,
    }
    if not snap.running:
        return view
    ok, reason = check_search_params(snap.params)
    view["filter_ok"], view["filter_reason"] = ok, reason
    if not snap.open:
        return view
    view["open"] = True
    view["messages"] = [
        {"own": bool(m.get("own")), "text": str(m.get("text") or "")}
        for m in snap.messages
    ]
    if profile is None:
        view["state"] = BLOCKED
        view["reason"] = "Заполни свой профиль: возраст 18+."
        return view
    result = hints(view["messages"], profile, minor_check=mentions_minor)
    view["state"], view["reason"] = result["state"], result["reason"]
    if result["state"] == BLOCKED or not ok:
        return view
    view["options"] = result["options"]
    view["can_send"] = True
    return view


def check_send(view: dict[str, Any], text: str) -> str | None:
    """Почему отправить нельзя (None — можно)."""
    text = (text or "").strip()
    if not text:
        return "Пустое сообщение"
    if len(text) > MAX_TEXT:
        return "Слишком длинное сообщение"
    if not view.get("open"):
        return "Чат не открыт"
    if not view.get("filter_ok"):
        return view.get("filter_reason") or "На Некто не выставлен фильтр 18+"
    if not view.get("can_send"):
        return view.get("reason") or "Подсказчик выключен для этого чата"
    return None
