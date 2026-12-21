# Auth blueprint — login / logout / session management.

from __future__ import annotations

import http.client
import os
import time
from functools import wraps
from urllib.parse import urlsplit

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for

from web.csrf import wants_json

auth_bp = Blueprint("auth", __name__)

# Вход через Redline ID (общий вход сайтов Redline, кука на *.redline.surf).
# DVAI_REDLINE_ID_VERIFY — адрес проверки на этой же машине, например
# http://127.0.0.1:9092/auth/api/verify. Пусто — работает только пароль.
# DVAI_PUBLIC_ORIGIN — внешний адрес сайта (https://dvai.home.redline.surf),
# туда Redline ID вернёт после входа.
REDLINE_ID_RECHECK_SEC = 600


class RedlineIdUnavailable(Exception):
    """Redline ID не ответил — пускаем по старому паролю."""


def _public_url() -> str:
    origin = os.environ.get("DVAI_PUBLIC_ORIGIN", "").rstrip("/")
    if not origin:
        return request.url
    return origin + request.full_path.rstrip("?")


def redline_id_check() -> tuple[bool, str | None]:
    """Спрашивает Redline ID про куку браузера.

    Возвращает (True, user) при входе, (False, адрес входа) если не вошёл.
    Бросает RedlineIdUnavailable, если сервис не ответил.
    """
    verify = os.environ.get("DVAI_REDLINE_ID_VERIFY", "")
    parts = urlsplit(verify)
    if parts.scheme != "http" or not parts.hostname:
        raise RedlineIdUnavailable("not configured")
    public = urlsplit(_public_url())
    headers = {
        "X-Forwarded-Proto": public.scheme or "https",
        "X-Forwarded-Host": public.netloc,
        "X-Forwarded-Uri": (public.path or "/") + (("?" + public.query) if public.query else ""),
    }
    cookie = request.headers.get("Cookie")
    if cookie:
        headers["Cookie"] = cookie
    try:
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=3)
        conn.request("GET", parts.path or "/", headers=headers)
        resp = conn.getresponse()
        resp.read()
        status = resp.status
        location = resp.getheader("Location")
        user = resp.getheader("Remote-User")
        conn.close()
    except OSError as exc:
        raise RedlineIdUnavailable(str(exc)) from exc
    if 200 <= status < 300:
        return True, user or "redline-id"
    if status in (301, 302, 303, 307) and location:
        return False, location
    raise RedlineIdUnavailable(f"status {status}")


def _safe_next() -> str:
    """Куда вернуть после входа: только путь на этом же сайте."""
    nxt = request.args.get("next", "")
    parts = urlsplit(nxt)
    if parts.path.startswith("/") and not parts.path.startswith("//") and not parts.path.startswith("/login"):
        return parts.path + (("?" + parts.query) if parts.query else "")
    return url_for("chat.index")


def login_required(f):  # type: ignore[no-untyped-def]
    """Decorator — все страницы кроме /login требуют авторизации.

    Если настроен Redline ID: вход по нему (и повторная проверка раз в 10 минут),
    пароль остаётся запасным, когда Redline ID недоступен.
    """
    @wraps(f)
    def decorated(*args, **kwargs):  # type: ignore[no-untyped-def]
        via_rid = session.get("auth_via") == "redline-id"
        fresh = time.time() - float(session.get("rid_checked", 0)) < REDLINE_ID_RECHECK_SEC
        if session.get("authenticated") and (not via_rid or fresh):
            return f(*args, **kwargs)
        try:
            ok, data = redline_id_check()
        except RedlineIdUnavailable:
            if session.get("authenticated"):
                return f(*args, **kwargs)
            target = url_for("auth.login", next=request.url)
            if wants_json():
                return jsonify(ok=False, error="Сессия истекла — войди снова", login=target), 401
            return redirect(target)
        if ok:
            session["authenticated"] = True
            session["auth_via"] = "redline-id"
            session["rid_checked"] = time.time()
            session.permanent = True
            return f(*args, **kwargs)
        session.pop("authenticated", None)
        session.pop("auth_via", None)
        target = data or url_for("auth.login", next=request.url)
        if wants_json():
            return jsonify(ok=False, error="Сессия истекла — войди снова", login=target), 401
        return redirect(target)
    return decorated


@auth_bp.route("/login", methods=["GET", "POST"])
def login() -> str | tuple:
    if session.get("authenticated"):
        return redirect(url_for("chat.index"))

    # С Redline ID форма пароля — только запасная: открыта по ?password=1
    # или когда Redline ID не ответил.
    if request.method == "GET" and request.args.get("password") != "1":
        try:
            ok, data = redline_id_check()
        except RedlineIdUnavailable:
            ok, data = None, None
        if ok:
            session["authenticated"] = True
            session["auth_via"] = "redline-id"
            session["rid_checked"] = time.time()
            session.permanent = True
            return redirect(_safe_next())
        if ok is False and data:
            return redirect(data)

    if request.method == "POST":
        from flask import current_app
        cfg = current_app.config["WEB_CONFIG"]

        # CSRF check
        token = request.form.get("csrf_token", "")
        if token != session.get("_csrf_token"):
            flash("Ошибка безопасности. Попробуйте ещё раз.", "error")
            return render_template("login.html"), 403

        password = request.form.get("password", "")
        if cfg.check_password(password):
            session["authenticated"] = True
            session["auth_via"] = "password"
            session.permanent = True
            return redirect(_safe_next())
        else:
            flash("Неверный пароль", "error")

    return render_template("login.html")


@auth_bp.route("/logout", methods=["POST"])
def logout() -> tuple:
    token = request.form.get("csrf_token", "")
    if token != session.get("_csrf_token"):
        flash("Ошибка безопасности.", "error")
        return render_template("login.html"), 403
    session.clear()
    flash("Вы вышли из системы", "info")
    return redirect(url_for("auth.login"))
