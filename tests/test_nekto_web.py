"""Вкладка «Некто» (18+): правила подсказок/отправки и роуты сайта.

Браузер подменён: настоящий Chromium в тестах не запускается.
"""
from __future__ import annotations

import json

import pytest
import yaml

from services.nekto.browser import Snapshot
from services.nekto.panel import build_view, check_send, normalize_profile, save_profile
from tests.test_web import _login, client, sync_db, web_cfg  # noqa: F401  (фикстуры сайта)

ADULT_PARAMS = {
    "topic": "talk", "mySex": "M", "myAge": {"talk": "18,21"},
    "wishAges": {"talk": ["18,21", "22,25"]},
}
ANY_AGE_PARAMS = {"topic": "talk", "mySex": "M", "myAge": {"talk": "18,21"}, "wishAges": {"talk": []}}
PROFILE = {"age": 20, "name": "Макс", "city": None, "music": ["рок"], "interests": []}


def snap(messages=(), params=ADULT_PARAMS, open_=True, running=True) -> Snapshot:
    return Snapshot(
        running=running, open=open_, params=params,
        messages=[{"own": own, "text": t} for own, t in messages],
    )


# ── Правила ──────────────────────────────────────────────────────────

def test_profile_requires_adult_age() -> None:
    assert normalize_profile({"age": 17}) is None
    assert normalize_profile({"age": "17"}) is None
    assert normalize_profile({}) is None
    assert normalize_profile({"age": "20", "music": "рок, джаз"})["music"] == ["рок", "джаз"]


def test_save_profile_refuses_minor(tmp_path) -> None:
    path = tmp_path / "p.json"
    assert save_profile(path, {"age": 16}) is None
    assert not path.exists()
    assert save_profile(path, {"age": 20})["age"] == 20
    assert json.loads(path.read_text(encoding="utf-8"))["age"] == 20


def test_no_hints_without_adult_filter() -> None:
    v = build_view(snap([(False, "привет")], params=ANY_AGE_PARAMS), PROFILE)
    assert v["open"] and not v["filter_ok"]
    assert v["options"] == [] and not v["can_send"]
    assert check_send(v, "привет")


def test_adult_filter_gives_hints_and_send() -> None:
    v = build_view(snap([(False, "привет")]), PROFILE)
    assert v["filter_ok"] and v["can_send"] and v["options"]
    assert check_send(v, "Привет) сколько тебе лет?") is None


@pytest.mark.parametrize("text", ["мне 16", "мне 17 лет", "я в 10 классе"])
def test_minor_blocks_chat(text: str) -> None:
    v = build_view(snap([(False, "привет"), (True, "сколько тебе лет?"), (False, text)]), PROFILE)
    assert v["state"] == "BLOCKED"
    assert v["options"] == [] and not v["can_send"]
    assert check_send(v, "ок")


def test_block_stays_after_more_messages() -> None:
    msgs = [(False, "мне 16"), (True, "пока"), (False, "шучу мне 20")]
    v = build_view(snap(msgs), PROFILE)
    assert v["state"] == "BLOCKED" and not v["can_send"]


def test_no_profile_no_send() -> None:
    v = build_view(snap([(False, "привет")]), None)
    assert not v["can_send"] and v["options"] == []


def test_not_running() -> None:
    v = build_view(snap(running=False), PROFILE)
    assert not v["running"] and not v["can_send"]


def test_empty_or_long_text_refused() -> None:
    v = build_view(snap([(False, "привет")]), PROFILE)
    assert check_send(v, "   ")
    assert check_send(v, "а" * 1001)


# ── Сайт ─────────────────────────────────────────────────────────────

class FakeBrowser:
    def __init__(self, s: Snapshot) -> None:
        self.s = s
        self.calls: list[tuple] = []

    def snapshot(self) -> Snapshot:
        return self.s

    def start(self) -> None:
        self.calls.append(("start",))

    def stop(self) -> None:
        self.calls.append(("stop",))

    def scroll(self, dy) -> None:
        self.calls.append(("scroll", dy))

    def click(self, x, y) -> None:
        self.calls.append(("click", x, y))

    def send_text(self, text) -> None:
        self.calls.append(("send", text))

    def end_chat(self) -> None:
        self.calls.append(("end",))


def _enable(tmp_path, enabled=True) -> None:
    path = tmp_path / "config.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["nekto"] = {"enabled": enabled}
    path.write_text(yaml.dump(cfg, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def nekto(client, tmp_path):  # noqa: F811
    _enable(tmp_path)
    fake = FakeBrowser(snap([(False, "привет")]))
    app = client.application
    app.config["NEKTO_BROWSER"] = fake
    app.config["NEKTO_PROFILE_PATH"] = tmp_path / "nekto_profile.json"
    (tmp_path / "nekto_profile.json").write_text(json.dumps(PROFILE), encoding="utf-8")
    _login(client)
    with client.session_transaction() as sess:
        token = sess.get("_csrf_token", "")
    return client, fake, token


def test_disabled_is_404(client, tmp_path) -> None:  # noqa: F811
    _login(client)
    assert client.get("/nekto/").status_code == 404
    assert "nekto-open" not in client.get("/dialogs").get_data(as_text=True)


def test_page_and_nav(nekto) -> None:
    c, _, _ = nekto
    html = c.get("/nekto/").get_data(as_text=True)
    assert "только 18+" in html and 'id="nk-send"' in html
    assert "nekto-open" in c.get("/dialogs").get_data(as_text=True)


def test_state_json(nekto) -> None:
    c, _, _ = nekto
    data = c.get("/nekto/state").get_json()
    assert data["can_send"] and data["options"]


def test_send_goes_to_browser(nekto) -> None:
    c, fake, token = nekto
    resp = c.post("/nekto/send", data={"text": "Привет)", "csrf_token": token})
    assert resp.status_code == 200
    assert ("send", "Привет)") in fake.calls


def test_send_refused_for_minor(nekto) -> None:
    c, fake, token = nekto
    fake.s = snap([(False, "мне 16")])
    resp = c.post("/nekto/send", data={"text": "ок", "csrf_token": token})
    assert resp.status_code == 400
    assert not any(call[0] == "send" for call in fake.calls)


def test_send_refused_without_filter(nekto) -> None:
    c, fake, token = nekto
    fake.s = snap([(False, "привет")], params=ANY_AGE_PARAMS)
    assert c.post("/nekto/send", data={"text": "ок", "csrf_token": token}).status_code == 400
    assert not any(call[0] == "send" for call in fake.calls)


def test_send_needs_csrf(nekto) -> None:
    c, fake, _ = nekto
    assert c.post("/nekto/send", data={"text": "ок"}).status_code == 403
    assert not fake.calls


def test_click_and_bounds(nekto) -> None:
    c, fake, token = nekto
    assert c.post("/nekto/click", data={"x": "0.5", "y": "0.25", "csrf_token": token}).status_code == 200
    assert ("click", 0.5, 0.25) in fake.calls
    assert c.post("/nekto/click", data={"x": "2", "y": "0", "csrf_token": token}).status_code == 400


def test_start_needs_profile(nekto, tmp_path) -> None:
    c, fake, token = nekto
    (tmp_path / "nekto_profile.json").unlink()
    assert c.post("/nekto/start", data={"csrf_token": token}).status_code == 400
    assert ("start",) not in fake.calls


def test_profile_save_refuses_minor(nekto, tmp_path) -> None:
    c, _, token = nekto
    assert c.post("/nekto/profile", data={"age": "17", "csrf_token": token}).status_code == 400
    ok = c.post("/nekto/profile", data={"age": "21", "music": "рок", "csrf_token": token})
    assert ok.status_code == 200
    saved = json.loads((tmp_path / "nekto_profile.json").read_text(encoding="utf-8"))
    assert saved["age"] == 21 and saved["music"] == ["рок"]


def test_scroll(nekto) -> None:
    c, fake, token = nekto
    assert c.post("/nekto/scroll", data={"dy": "300", "csrf_token": token}).status_code == 200
    assert ("scroll", 300.0) in fake.calls
