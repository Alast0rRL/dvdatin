"""Только 18+ (владелец, 2026-12-26): граница в конфиге и на сайте не ниже 18,
анкета без возраста — отказ, возраст младше 18 в тексте анкеты — отказ, чат,
где она назвала возраст младше 18, бот больше не ведёт."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

from app.config import AgeFilterConfig, AppConfig, FiltersConfig, MatchIntroConfig, MatchScriptConfig
from collectors.match_dialogs import script_notice
from collectors.match_intro import UNDERAGE as INTRO_UNDERAGE, MatchIntro
from models.filter import FilterDecision, FilterReason
from services import match_script_rules as rules
from services.feature_extractor import FeatureExtractor
from services.filter_engine import FilterEngine
from services.underage import MIN_ADULT_AGE, minor_evidence
from tests.mocks import async_iter
from tests.test_filter import make_profile
from tests.test_match_greeter import LEO
from tests.test_match_intro import GREETING_STICKER, due_row, make_client, make_db, run
from tests.test_web import _login, client, sync_db, web_cfg  # noqa: F401  (фикстуры сайта)


# ── Распознавание возраста младше 18 в тексте ────────────────────────

@pytest.mark.parametrize("text", [
    "Мне 16", "мне уже 17)", "16 лет, спб", "возраст 15", "в 10 классе",
    "учусь в 11-м классе", "скоро 18", "18 будет в мае", "Мне 17 лет, люблю котов",
])
def test_minor_found(text: str) -> None:
    assert minor_evidence(text)


@pytest.mark.parametrize("text", [
    "мне 18", "мне 19 лет", "закончила 11 класс", "после 9 класса в колледже",
    "ты классный", "5 классных фильмов", "2016 г", "мне 20, учусь", "", "привет",
])
def test_minor_not_found(text: str) -> None:
    assert minor_evidence(text) is None


# ── Граница возраста в конфиге ───────────────────────────────────────

def test_config_min_raised_to_18() -> None:
    assert MIN_ADULT_AGE == 18
    cfg = AgeFilterConfig(min=17, max=21)
    assert (cfg.min, cfg.max) == (18, 21)
    low = AgeFilterConfig(min=14, max=16)
    assert (low.min, low.max) == (18, 18)


def test_filters_compat_fields_raised() -> None:
    f = FiltersConfig(age={"min": 17, "max": 21})
    assert f.age_min == 18 and f.age.min == 18


def test_config_too_old_still_error() -> None:
    with pytest.raises(ValueError):
        AgeFilterConfig(min=18, max=101)


# ── Фильтр анкет ─────────────────────────────────────────────────────

def _engine(age_min: int = 17) -> FilterEngine:
    cfg = AppConfig(**{
        "telegram": {"api_id": 123, "api_hash": "abc"},
        "filters": {"age": {"min": age_min, "max": 21},
                    "city": {"allowed": ["Санкт-Петербург"]}},
    })
    return FilterEngine(cfg)


def test_age_17_rejected_even_if_config_says_17() -> None:
    result = _engine().evaluate(make_profile(age=17, normalized_city="Санкт-Петербург"))
    assert result.decision == FilterDecision.REJECT
    assert FilterReason.AGE_OUT_OF_RANGE in result.reasons


def test_unknown_age_rejected() -> None:
    for age in (None, 0):
        result = _engine().evaluate(make_profile(age=age, normalized_city="Санкт-Петербург"))
        assert result.decision == FilterDecision.REJECT
        assert FilterReason.AGE_UNKNOWN in result.reasons


def test_adult_passes() -> None:
    result = _engine().evaluate(make_profile(age=18, normalized_city="Санкт-Петербург"))
    assert result.decision == FilterDecision.PASS


# ── Текст анкеты ─────────────────────────────────────────────────────

@pytest.mark.parametrize("age", [None, 18, 19])
def test_profile_text_minor_is_hard_negative(age: int | None) -> None:
    result = FeatureExtractor().extract(description="мне 16, люблю котов", age=age)
    assert any(f.name == "underage" for f in result.hard_negatives)


def test_profile_text_adult_no_underage() -> None:
    result = FeatureExtractor().extract(description="мне 19, люблю котов", age=19)
    assert not any(f.name == "underage" for f in result.hard_negatives)


# ── Сайт: форма фильтров ─────────────────────────────────────────────

def test_settings_form_raises_min(client, tmp_path) -> None:
    _login(client)
    with client.session_transaction() as sess:
        token = sess.get("_csrf_token", "")
    resp = client.post(
        "/settings/filters",
        data={"age_min": "15", "age_max": "16", "city_allowed": "",
              "csrf_token": token},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    with open(tmp_path / "config.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    assert cfg["filters"]["age"] == {"min": 18, "max": 18}


def test_settings_inputs_min_18() -> None:
    from pathlib import Path

    html = Path("web/templates/partials/app_settings.html").read_text(encoding="utf-8")
    assert 'min="14"' not in html
    assert 'name="age_min" class="input" min="18"' in html


# ── Переписка: сценарий после анкеты ─────────────────────────────────

@pytest.mark.parametrize("text", ["мне 16", "Мне 17 лет вообще-то", "я в 10 классе"])
def test_chat_minor_classified(text: str) -> None:
    assert rules.classify(text) == rules.MINOR


@pytest.mark.parametrize("step", [rules.AFTER_PIN, rules.WAIT_MORE, rules.TELL_ME, rules.WAKE_UP])
def test_chat_minor_stops_script(step: str) -> None:
    key, nxt = rules.decide(step, rules.MINOR)
    assert key is None
    assert nxt == rules.UNDERAGE
    assert nxt not in rules.ACTIVE_STEPS


def test_chat_minor_strongest() -> None:
    kinds = [rules.classify(t) for t in ("иди нафиг", "мне 16", "ты бот?")]
    assert rules.strongest(kinds) == rules.MINOR


def test_chat_notice_for_owner() -> None:
    text = script_notice({"username": "rosa", "name": "Роза"}, rules.UNDERAGE, rules.MINOR, "dvai")
    assert "меньше 18" in text and "@rosa" in text


# ── Переписка: до анкеты ─────────────────────────────────────────────

def test_before_card_minor_plan() -> None:
    assert rules.decide_before_card(["привет", "мне 15"]) == "underage"


def test_intro_not_sent_to_minor() -> None:
    db = make_db()
    client = make_client()
    items = [
        SimpleNamespace(
            id=10, out=False, message="Привет, мне 16", sticker=None,
            date=datetime.fromisoformat("2026-10-29T10:01:00+00:00"),
        ),
        GREETING_STICKER,
    ]
    client.iter_messages = MagicMock(side_effect=lambda *a, **k: async_iter(items))
    client.send_message = AsyncMock(return_value=SimpleNamespace(id=500))
    intro = MatchIntro(MatchIntroConfig(), db, LEO, script_config=MatchScriptConfig())
    status = run(intro.send_intro(client, "dvai_2", due_row()))
    assert status == INTRO_UNDERAGE
    client.send_message.assert_not_called()
    client.forward_messages.assert_not_called()
    assert db.update_match_dialog.await_args.kwargs["status"] == INTRO_UNDERAGE
