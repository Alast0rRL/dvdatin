"""Общие помощники для CSRF-проверки в web-роутах.

Сессионный токен меняется при повторном логине в другой вкладке или после
рестарта приложения. Страница, открытая до этого, отправляет старый токен и
получает 403. Вместо «голой» ошибки возвращаем пользователя на ту же страницу
с понятным flash-сообщением (или JSON с новым токеном для fetch-роутов),
чтобы действие можно было повторить без ручного копирования URL.
"""

from __future__ import annotations

import hmac
from typing import Any
from urllib.parse import urlparse

from flask import flash, jsonify, redirect, request, session, url_for
from loguru import logger

#: Сообщение для пользователя при протухшем CSRF-токене.
STALE_PAGE_MESSAGE = "Страница устарела — обновлена, повтори действие"


def csrf_valid() -> bool:
    """Проверяет CSRF-токен формы против токена в сессии."""
    token = request.form.get("csrf_token", "")
    expected = session.get("_csrf_token", "")
    return bool(expected) and hmac.compare_digest(str(token), str(expected))


def wants_json() -> bool:
    """Определяет, ждёт ли клиент JSON-ответ (fetch/XHR/API)."""
    if request.headers.get("X-Requested-With") == "fetch":
        return True
    if request.is_json:
        return True
    return request.accept_mimetypes.best == "application/json"


def safe_back_target() -> str:
    """Возвращает безопасный локальный URL для возврата после ошибки CSRF.

    Приоритет: явный ``next`` из формы -> referrer того же хоста -> главная.
    """
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/") and not nxt.startswith("//"):
        return nxt

    referrer = request.referrer or ""
    if referrer:
        parsed = urlparse(referrer)
        if parsed.netloc == request.host:
            path = parsed.path or "/"
            if parsed.query:
                path = f"{path}?{parsed.query}"
            if path.startswith("/") and not path.startswith("//"):
                return path
    return url_for("chat.index")


def csrf_failure_response(as_json: bool | None = None) -> tuple[Any, int] | Any:
    """Строит ответ при невалидном CSRF-токене.

    Логирует событие, затем возвращает JSON (для fetch) или redirect+flash
    (для обычных форм). В JSON отдаём свежий токен сессии, чтобы фронт мог
    повторить запрос один раз без перезагрузки страницы.
    """
    logger.warning(f"CSRF: устаревший токен — {request.method} {request.path}")
    if as_json is None:
        as_json = wants_json()
    if as_json:
        return (
            jsonify(
                ok=False,
                error=STALE_PAGE_MESSAGE,
                csrf_token=session.get("_csrf_token", ""),
            ),
            403,
        )
    flash(STALE_PAGE_MESSAGE, "warning")
    return redirect(safe_back_target())
