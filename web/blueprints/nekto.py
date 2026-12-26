"""Вкладка «Некто»: nekto.me в браузере на сервере + подсказки ответов (18+).

Переписка видна только на странице; в базу и в лог не пишется. Отправляет
сообщение только владелец кнопкой «Отправить»; подсказка лишь вставляет текст
в поле ввода. Без фильтра 18+ на Некто и при возрасте собеседницы младше 18
отправка запрещена и на сервере (``panel.check_send``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from flask import (
    Blueprint, Response, abort, current_app, jsonify, render_template, request,
)

from services.nekto.browser import NektoBrowser
from services.nekto.panel import build_view, check_send, load_profile, save_profile
from web.blueprints.auth import login_required
from web.csrf import csrf_failure_response, csrf_valid

nekto_bp = Blueprint("nekto", __name__, url_prefix="/nekto")

CONFIG_PATH = Path("config/config.yaml")
#: Профиль владельца для подсказок (возраст, имя, город, музыка) — вне git.
PROFILE_PATH = Path("data/nekto_profile.json")

_browser: NektoBrowser | None = None


def _nekto_config() -> dict[str, Any]:
    path = Path(current_app.config.get("CONFIG_PATH", CONFIG_PATH))
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    section = raw.get("nekto")
    return section if isinstance(section, dict) else {}


def _enabled() -> bool:
    return bool(_nekto_config().get("enabled"))


def _browser_instance() -> NektoBrowser:
    global _browser
    injected = current_app.config.get("NEKTO_BROWSER")
    if injected is not None:
        return injected
    if _browser is None:
        _browser = NektoBrowser(headless=bool(_nekto_config().get("headless", True)))
    return _browser


def _profile_path() -> Path:
    return Path(current_app.config.get("NEKTO_PROFILE_PATH", PROFILE_PATH))


def _view() -> dict[str, Any]:
    snap = _browser_instance().snapshot()
    view = build_view(snap, load_profile(_profile_path()))
    view["screen_at"] = snap.screen_at
    return view


@nekto_bp.app_context_processor
def _nekto_nav() -> dict[str, Any]:
    """Ссылка «Некто» в шапке — только когда вкладка включена."""
    try:
        return {"nekto_enabled": _enabled()}
    except RuntimeError:
        return {"nekto_enabled": False}


def _guard() -> None:
    if not _enabled():
        abort(404)


@nekto_bp.route("/", methods=["GET"])
@login_required
def index() -> str:
    _guard()
    return render_template("nekto.html", profile=load_profile(_profile_path()) or {})


@nekto_bp.route("/state", methods=["GET"])
@login_required
def state() -> Any:
    _guard()
    return jsonify(_view())


@nekto_bp.route("/screen.jpg", methods=["GET"])
@login_required
def screen() -> Any:
    _guard()
    shot = _browser_instance().snapshot().screen
    if not shot:
        abort(404)
    resp = Response(shot, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _post_ok() -> Any:
    _guard()
    if not csrf_valid():
        return csrf_failure_response(as_json=True)
    return None


@nekto_bp.route("/start", methods=["POST"])
@login_required
def start() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    if load_profile(_profile_path()) is None:
        return jsonify(ok=False, error="Сначала заполни профиль: возраст 18+"), 400
    _browser_instance().start()
    return jsonify(ok=True)


@nekto_bp.route("/stop", methods=["POST"])
@login_required
def stop() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    _browser_instance().stop()
    return jsonify(ok=True)


@nekto_bp.route("/click", methods=["POST"])
@login_required
def click() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    try:
        x = float(request.form.get("x", ""))
        y = float(request.form.get("y", ""))
    except ValueError:
        return jsonify(ok=False, error="Нет координат"), 400
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return jsonify(ok=False, error="Мимо экрана"), 400
    _browser_instance().click(x, y)
    return jsonify(ok=True)


@nekto_bp.route("/scroll", methods=["POST"])
@login_required
def scroll() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    try:
        dy = float(request.form.get("dy", ""))
    except ValueError:
        return jsonify(ok=False, error="Нет прокрутки"), 400
    _browser_instance().scroll(dy)
    return jsonify(ok=True)


@nekto_bp.route("/send", methods=["POST"])
@login_required
def send() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    text = (request.form.get("text") or "").strip()
    why = check_send(_view(), text)
    if why:
        return jsonify(ok=False, error=why), 400
    _browser_instance().send_text(text)
    return jsonify(ok=True)


@nekto_bp.route("/end", methods=["POST"])
@login_required
def end() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    _browser_instance().end_chat()
    return jsonify(ok=True)


@nekto_bp.route("/profile", methods=["POST"])
@login_required
def profile() -> Any:
    if (bad := _post_ok()) is not None:
        return bad
    saved = save_profile(_profile_path(), {
        "age": request.form.get("age", ""),
        "name": request.form.get("name", ""),
        "city": request.form.get("city", ""),
        "music": request.form.get("music", ""),
        "interests": request.form.get("interests", ""),
    })
    if saved is None:
        return jsonify(ok=False, error="Возраст должен быть числом от 18"), 400
    return jsonify(ok=True, profile=saved)
