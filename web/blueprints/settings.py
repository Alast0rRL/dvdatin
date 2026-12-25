# Settings blueprint — filter config, preferences, mode control.

from __future__ import annotations

from pathlib import Path

import yaml
from flask import Blueprint, current_app, flash, redirect, request, url_for
from loguru import logger

from web.csrf import csrf_failure_response, csrf_valid

from web.blueprints.auth import login_required
from web.db import SyncDB
from services.underage import MIN_ADULT_AGE

settings_bp = Blueprint("settings", __name__)

CONFIG_PATH = Path("config/config.yaml")
PREFERENCES_PATH = Path("config/preferences.yaml")
PREFERENCES_EXAMPLE = Path("config/preferences.example.yaml")


def _get_db() -> SyncDB:
    return current_app.config["SYNC_DB"]


def _get_config_path() -> Path:
    from flask import current_app
    return current_app.config.get("CONFIG_PATH", CONFIG_PATH)


@settings_bp.route("/settings", methods=["GET"])
@login_required
def settings() -> tuple:
    """Настроек больше нет отдельной страницей — они в панели на главном экране."""
    return redirect(url_for("chat.index"))


@settings_bp.route("/settings/filters", methods=["POST"])
@login_required
def update_filters() -> tuple:
    """Обновляет настройки фильтров в config.yaml."""
    if not csrf_valid():
        return csrf_failure_response()

    config_path = _get_config_path()
    age_min = request.form.get("age_min", 18, type=int)
    age_max = request.form.get("age_max", 19, type=int)
    # Только 18+: меньшее с формы поднимается до 18.
    age_min = max(age_min or MIN_ADULT_AGE, MIN_ADULT_AGE)
    age_max = max(age_max or age_min, age_min)
    city_raw = request.form.get("city_allowed", "")
    city_allowed = [c.strip() for c in city_raw.split(",") if c.strip()]

    try:
        _update_filters_in_yaml(config_path, age_min, age_max, city_allowed)
        flash("Фильтры обновлены", "success")
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (filters)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")

    return redirect(url_for("chat.index"))


@settings_bp.route("/settings/strictness", methods=["POST"])
@login_required
def update_strictness() -> tuple:
    """Строгость отбора: photo_taste.like_share в config.yaml и на лету."""
    from app.strictness import STRICTNESS_PRESETS

    if not csrf_valid():
        return csrf_failure_response()

    key = (request.form.get("strictness") or "").strip()
    if key not in STRICTNESS_PRESETS:
        flash("Неизвестная строгость", "error")
        return redirect(url_for("chat.index"))

    label, share = STRICTNESS_PRESETS[key]
    path = _get_config_path()
    try:
        if path.exists():
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        photo = raw.get("photo_taste") or {}
        photo["like_share"] = share
        raw["photo_taste"] = photo
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(raw, f, allow_unicode=True, default_flow_style=False)
        from web.actions import set_like_share_sync
        status = set_like_share_sync(share)
        tail = (" — применено сразу" if status == "OK"
                else " — применится после перезапуска бота")
        flash(f"Строгость: {label}{tail}", "success")
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (strictness)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")

    return redirect(url_for("chat.index"))


@settings_bp.route("/settings/city", methods=["POST"])
@login_required
def update_city_preset() -> tuple:
    """Переключает городской пресет (города, радиус, utc_offset_hours)."""
    if not csrf_valid():
        return csrf_failure_response()

    preset_key = (request.form.get("city_preset") or "").strip()
    config_path = _get_config_path()
    try:
        from app.city_presets import CITY_PRESETS, apply_city_preset

        if config_path.exists():
            with open(config_path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
        else:
            raw = {}
        apply_city_preset(raw, preset_key)
        with open(config_path, "w", encoding="utf-8") as f:
            yaml.dump(raw, f, allow_unicode=True, default_flow_style=False)
        title = CITY_PRESETS[preset_key]["title"]
        flash(f"Город: {title}", "success")
    except ValueError:
        flash(f"Неизвестный пресет города: {preset_key}", "error")
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (city)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")

    return redirect(url_for("chat.index"))


@settings_bp.route("/settings/mode", methods=["POST"])
@login_required
def update_mode() -> tuple:
    """Переключатели аккаунта: «Скроллинг» ленты и «Авто» (переписка в личке).

    Кнопка в строке аккаунта шлёт ``toggle`` (scroll|auto), ``value`` (on|off)
    и ``account_session``. Старая форма с ``mode`` (OBSERVE/SEMI_AUTO/AUTO)
    тоже принимается: с аккаунтом — переводится в переключатели, без
    аккаунта — прежний общий режим. Персистит в config.yaml И переключает
    живой коллектор через бридж (web.actions) — без рестарта.
    """
    if not csrf_valid():
        return csrf_failure_response()

    # Кнопки строки аккаунта: scroll=on|off или auto=on|off.
    toggle = next((k for k in ("scroll", "auto") if k in request.form), "")
    toggle_value = request.form.get(toggle, "") if toggle else ""
    mode_str = request.form.get("mode", "OBSERVE")
    # Строка аккаунта в шапке присылает его сессию; без неё — основной аккаунт.
    account = (request.form.get("account_session") or "").strip()
    redirect_target = request.form.get("next", "")
    if not redirect_target or not redirect_target.startswith("/") or redirect_target.startswith("//"):
        redirect_target = url_for("chat.index")

    from core.types import Mode
    config_path = _get_config_path()
    accounts, primary = _get_accounts(config_path)
    if account and account not in [a["session"] for a in accounts]:
        flash(f"Аккаунт {account!r} не найден", "error")
        return redirect(redirect_target)

    if toggle or account:
        return _update_controls(
            config_path, accounts, account or primary, toggle,
            toggle_value, mode_str, redirect_target,
        )

    try:
        mode = Mode(mode_str)
    except ValueError:
        flash(f"Неизвестный режим: {mode_str}", "error")
        return redirect(redirect_target)

    # Пока лимит ❤️ исчерпан, SEMI_AUTO/AUTO не включаем (лента встанет).
    from web.actions import mode_block_reason_sync
    block_reason = mode_block_reason_sync(mode)
    if block_reason is not None:
        flash(block_reason, "like_limit")
        return redirect(redirect_target)

    live_status = "OK"
    try:
        from app.config import AppConfig
        config = AppConfig.load(config_path)
        config.persist_mode(config_path, mode)
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (mode)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")
        return redirect(redirect_target)

    # Живое переключение: обновляем AutoActionEngine и пробуем запустить ленту.
    try:
        from web.actions import set_mode_sync
        live_status = set_mode_sync(mode)
    except Exception as e:
        from loguru import logger
        logger.error(f"Web mode switch: {type(e).__name__}: {e!r}")
        live_status = "ERROR"

    if live_status == "OK":
        flashed = f"Режим переключён на {mode.value} (активен сразу)"
    elif live_status == "ERROR":
        flashed = f"Режим сохранён, но не активирован на лету: {mode.value}"
    else:
        flashed = f"Режим переключён на {mode.value} (применится после перезапуска)"
    flash(flashed, "success" if live_status == "OK" else "warning")

    return redirect(redirect_target)


#: Подписи переключателей для сообщений сайта.
_TOGGLE_LABELS = {"scroll": "скроллинг", "auto": "авто"}


def _update_controls(
    config_path: Path, accounts: list[dict], account: str, toggle: str,
    value: str, mode_str: str, redirect_target: str,
) -> tuple:
    """Включает/выключает «Скроллинг» или «Авто» у аккаунта ``account``."""
    from app.config import AccountControls, AppConfig
    from core.types import Mode

    current = next(
        (AccountControls(scroll=a["scroll"], auto=a["auto"])
         for a in accounts if a["session"] == account),
        AccountControls(),
    )
    if toggle in _TOGGLE_LABELS:
        on = value == "on"
        new = current.model_copy(update={toggle: on})
        what = f"{_TOGGLE_LABELS[toggle]} {'включён' if on else 'выключен'}"
        if toggle == "auto":
            what = f"авто {'включено' if on else 'выключено'}"
    else:
        try:
            new = AccountControls.from_mode(Mode(mode_str))
        except ValueError:
            flash(f"Неизвестный режим: {mode_str}", "error")
            return redirect(redirect_target)
        what = f"режим {mode_str}"

    # Пока лимит ❤️ исчерпан, скроллинг не включаем (лента встанет).
    if new.scroll and not current.scroll:
        from web.actions import mode_block_reason_sync
        block_reason = mode_block_reason_sync(Mode.SEMI_AUTO, account or None)
        if block_reason is not None:
            flash(block_reason, "like_limit")
            return redirect(redirect_target)

    try:
        config = AppConfig.load(config_path)
        if account:
            config.persist_account_controls(config_path, account, new)
        else:
            config.persist_mode(config_path, new.legacy_mode)
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (controls)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")
        return redirect(redirect_target)

    try:
        from web.actions import set_controls_sync
        live_status = set_controls_sync(account or None, new.scroll, new.auto)
    except Exception as e:
        from loguru import logger
        logger.error(f"Web controls switch: {type(e).__name__}: {e!r}")
        live_status = "ERROR"

    who = f"{account}: " if account else ""
    if live_status == "OK":
        flash(f"{who}{what}", "success")
    elif live_status == "ERROR":
        flash(f"{who}{what} — сохранено, но не применено на лету", "warning")
    else:
        flash(f"{who}{what} (применится после перезапуска)", "warning")
    return redirect(redirect_target)


@settings_bp.route("/settings/redirect", methods=["POST"])
@login_required
def update_redirect() -> tuple:
    """Стрелка в строке аккаунта: личка после матча — с другого аккаунта.

    Каждое нажатие — следующий аккаунт по кругу, после последнего — снято
    (при двух аккаунтах — просто вкл/выкл). Персистит в config.yaml
    (``auto_actions.account_redirects``) и меняет живой коллектор.
    """
    if not csrf_valid():
        return csrf_failure_response()

    account = (request.form.get("account_session") or "").strip()
    redirect_target = request.form.get("next", "")
    if not redirect_target or not redirect_target.startswith("/") or redirect_target.startswith("//"):
        redirect_target = url_for("chat.index")

    config_path = _get_config_path()
    accounts, _ = _get_accounts(config_path)
    sessions = [a["session"] for a in accounts]
    if account not in sessions:
        flash(f"Аккаунт {account!r} не найден", "error")
        return redirect(redirect_target)

    others = [s for s in sessions if s != account]
    current = next((a["redirect"] for a in accounts if a["session"] == account), "")
    if current in others:
        idx = others.index(current) + 1
        target = others[idx] if idx < len(others) else ""
    else:
        target = others[0] if others else ""

    try:
        from app.config import AppConfig
        config = AppConfig.load(config_path)
        config.persist_account_redirect(config_path, account, target)
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (redirect)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")
        return redirect(redirect_target)

    try:
        from web.actions import set_redirect_sync
        live_status = set_redirect_sync(account, target)
    except Exception as e:
        from loguru import logger
        logger.error(f"Web redirect switch: {type(e).__name__}: {e!r}")
        live_status = "ERROR"

    what = (
        f"{account}: после матча пишу девушкам с {target}" if target
        else f"{account}: перенаправление снято, пишу со своего аккаунта"
    )
    if live_status == "OK":
        flash(what, "success")
    elif live_status == "ERROR":
        flash(f"{what} — сохранено, но не применено на лету", "warning")
    else:
        flash(f"{what} (применится после перезапуска)", "warning")
    return redirect(redirect_target)


@settings_bp.route("/settings/audience", methods=["POST"])
@login_required
def update_audience() -> tuple:
    """Кнопка «Девушки / Кенты» в строке аккаунта (режим «кенты»).

    Нажатие на аккаунте девушек делает его аккаунтом кентов (кенты — только
    на одном аккаунте, прежний возвращается к девушкам); на аккаунте кентов —
    возвращает девушек. Персистит ``friends`` в config.yaml, меняет на лету.
    """
    if not csrf_valid():
        return csrf_failure_response()

    account = (request.form.get("account_session") or "").strip()
    redirect_target = request.form.get("next", "")
    if not redirect_target or not redirect_target.startswith("/") or redirect_target.startswith("//"):
        redirect_target = url_for("chat.index")

    config_path = _get_config_path()
    accounts, _ = _get_accounts(config_path)
    if account not in [a["session"] for a in accounts]:
        flash(f"Аккаунт {account!r} не найден", "error")
        return redirect(redirect_target)
    is_friends = any(a["session"] == account and a["friends"] for a in accounts)
    target = "" if is_friends else account

    try:
        from app.config import AppConfig
        config = AppConfig.load(config_path)
        config.persist_friends_account(config_path, target)
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (audience)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")
        return redirect(redirect_target)

    try:
        from web.actions import set_friends_sync
        live_status = set_friends_sync(target)
    except Exception as e:
        from loguru import logger
        logger.error(f"Web audience switch: {type(e).__name__}: {e!r}")
        live_status = "ERROR"

    what = (
        f"{account}: ищет кентов (парней)" if target
        else f"{account}: ищет девушек"
    )
    if live_status == "OK":
        flash(what, "success")
    elif live_status == "ERROR":
        flash(f"{what} — сохранено, но не применено на лету", "warning")
    else:
        flash(f"{what} (применится после перезапуска)", "warning")
    return redirect(redirect_target)


@settings_bp.route("/settings/account", methods=["POST"])
@login_required
def update_account() -> tuple:
    """Делает аккаунт основным: его чат в ленте, с него ручные кнопки (на лету).

    Режимы аккаунтов не трогает — у каждого своя строка в шапке.
    """
    if not csrf_valid():
        return csrf_failure_response()

    account_session = request.form.get("account_session", "")
    redirect_target = request.form.get("next", "")
    if not redirect_target or not redirect_target.startswith("/") or redirect_target.startswith("//"):
        redirect_target = url_for("chat.index")

    config_path = _get_config_path()
    accounts, _ = _get_accounts(config_path)
    if account_session not in [a["session"] for a in accounts]:
        flash(f"Аккаунт {account_session!r} не найден", "error")
        return redirect(redirect_target)

    live_status = "OK"
    try:
        from app.config import AppConfig
        config = AppConfig.load(config_path)
        config.persist_account_session(config_path, account_session)
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (account)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")
        return redirect(redirect_target)

    # Живое переключение: обновляем AutoActionEngine и пробуем запустить ленту.
    try:
        from web.actions import set_account_sync
        live_status = set_account_sync(account_session)
    except Exception as e:
        from loguru import logger
        logger.error(f"Web account switch: {type(e).__name__}: {e!r}")
        live_status = "ERROR"

    if live_status == "OK":
        flashed = f"В ленте — {account_session} (основной аккаунт)"
    elif live_status == "ERROR":
        flashed = f"Аккаунт сохранён, но не активирован на лету: {account_session}"
    else:
        flashed = f"Аккаунт переключён на {account_session} (применится после перезапуска)"
    flash(flashed, "success" if live_status == "OK" else "warning")

    return redirect(redirect_target)


@settings_bp.route("/settings/preferences", methods=["POST"])
@login_required
def update_preferences() -> tuple:
    """Обновляет preferences.yaml (SKIP/LIKE правила)."""
    if not csrf_valid():
        return csrf_failure_response()

    config_path = _get_config_path()
    prefs_path = config_path.parent / "preferences.yaml"

    skip_raw = request.form.get("skip_rules", "")
    like_raw = request.form.get("like_rules", "")

    try:
        prefs_data = _parse_preferences_text(skip_raw, like_raw)
        with open(prefs_path, "w", encoding="utf-8") as f:
            yaml.dump(prefs_data, f, allow_unicode=True, default_flow_style=False)
        flash("Предпочтения обновлены", "success")
    except Exception:
        logger.exception("Web: не удалось сохранить настройки (preferences)")
        flash("Не удалось сохранить настройку — подробности в «Отладке» (кнопка в шапке)", "error")

    return redirect(url_for("chat.index"))


def _get_accounts(config_path: Path) -> tuple[list[dict], str]:
    """Возвращает список аккаунтов (session/phone) и текущий account_session.

    Читает config.yaml напрямую (без AppConfig-валидации порогов).
    """
    import yaml
    if not config_path.exists():
        return [], ""
    with open(config_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    accounts_raw = (raw.get("telegram") or {}).get("accounts") or []
    auto_actions = raw.get("auto_actions") or {}
    account_session = auto_actions.get("account_session", "")
    from app.config import account_controls_from_raw
    redirects = auto_actions.get("account_redirects") or {}
    if not isinstance(redirects, dict):
        redirects = {}
    friends_raw = raw.get("friends") or {}
    friends_session = (
        str(friends_raw.get("account_session") or "")
        if friends_raw.get("enabled") else ""
    )
    accounts = []
    for acc in accounts_raw:
        session = acc.get("session") or ""
        if session:
            # Переключатели — как AppConfig.controls_for (своя запись, иначе у
            # основного из project.mode, у остальных всё выключено).
            controls = account_controls_from_raw(raw, session)
            accounts.append({
                "session": session, "phone": acc.get("phone", ""),
                "scroll": controls.scroll, "auto": controls.auto,
                "mode": controls.legacy_mode.value,
                "redirect": str(redirects.get(session) or ""),
                "friends": bool(friends_session) and session == friends_session,
            })
    return accounts, account_session


def _load_preferences(prefs_path: Path) -> dict:
    """Загружает preferences.yaml."""
    if not prefs_path.exists():
        prefs_path = prefs_path.parent / "preferences.example.yaml"
    if not prefs_path.exists():
        return {"skip": [], "like": []}
    try:
        with open(prefs_path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {"skip": [], "like": []}
    except Exception:
        return {"skip": [], "like": []}


def _update_filters_in_yaml(
    path: Path, age_min: int, age_max: int, city_allowed: list[str]
) -> None:
    """Обновляет секцию filters в config.yaml."""
    if path.exists():
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    else:
        raw = {}

    filters = raw.get("filters") or {}
    filters["age"] = {"min": age_min, "max": age_max}
    city = filters.get("city") or {}
    city["allowed"] = city_allowed
    filters["city"] = city
    raw["filters"] = filters

    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(raw, f, allow_unicode=True, default_flow_style=False)


def _parse_preferences_text(skip_raw: str, like_raw: str) -> dict:
    """Парсит текстовые правила SKIP/LIKE в формат preferences.yaml."""
    skip_rules = []
    for line in skip_raw.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 2:
            skip_rules.append({"label": parts[0], "match": parts[1:]})
        else:
            skip_rules.append({"label": parts[0], "match": [parts[0]]})

    like_rules = []
    for line in like_raw.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 2:
            like_rules.append({"label": parts[0], "match": parts[1:]})
        else:
            like_rules.append({"label": parts[0], "match": [parts[0]]})

    return {
        "skip": skip_rules,
        "like": like_rules,
        "scoring": {"skip_is_hard": True, "clip_cannot_override_skip": True},
    }

