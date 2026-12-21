"""Вход в веб-интерфейс через Redline ID (web/blueprints/auth.py)."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tests.test_web import client, sync_db, web_cfg  # noqa: F401  (фикстуры)


class _Verify(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def do_GET(self) -> None:  # noqa: N802
        _Verify.seen.append(dict(self.headers))
        if "rl_id=good" in (self.headers.get("Cookie") or ""):
            self.send_response(200)
            self.send_header("Remote-User", "admin")
        else:
            host = self.headers.get("X-Forwarded-Host", "")
            uri = self.headers.get("X-Forwarded-Uri", "/")
            self.send_response(302)
            self.send_header("Location", f"https://home.redline.surf/auth/?rd=https://{host}{uri}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a) -> None:  # noqa: D401
        pass


@pytest.fixture
def verify_server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Verify)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _Verify.seen = []
    monkeypatch.setenv("DVAI_REDLINE_ID_VERIFY", f"http://127.0.0.1:{srv.server_port}/auth/api/verify")
    monkeypatch.setenv("DVAI_PUBLIC_ORIGIN", "https://dvai.home.redline.surf")
    yield srv
    srv.shutdown()


def test_without_redline_id_cookie_redirects_to_redline_login(client, verify_server) -> None:  # noqa: F811
    resp = client.get("/chat?x=1")
    assert resp.status_code == 302
    assert resp.headers["Location"] == "https://home.redline.surf/auth/?rd=https://dvai.home.redline.surf/chat?x=1"
    assert _Verify.seen[-1]["X-Forwarded-Host"] == "dvai.home.redline.surf"


def test_redline_id_cookie_lets_in_and_is_cached(client, verify_server) -> None:  # noqa: F811
    client.set_cookie("rl_id", "good", domain="localhost")
    assert client.get("/").status_code == 200
    n = len(_Verify.seen)
    assert client.get("/").status_code == 200
    assert len(_Verify.seen) == n  # повторно не спрашивает в течение 10 минут
    with client.session_transaction() as sess:
        assert sess["auth_via"] == "redline-id"


def test_redline_id_session_rechecked_after_timeout(client, verify_server) -> None:  # noqa: F811
    client.set_cookie("rl_id", "good", domain="localhost")
    assert client.get("/").status_code == 200
    client.delete_cookie("rl_id", domain="localhost")
    with client.session_transaction() as sess:
        sess["rid_checked"] = 0
    resp = client.get("/")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("https://home.redline.surf/auth/")


def test_redline_id_down_falls_back_to_password(client, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setenv("DVAI_REDLINE_ID_VERIFY", "http://127.0.0.1:9/auth/api/verify")
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_not_configured_keeps_password_login(client, monkeypatch) -> None:  # noqa: F811
    monkeypatch.delenv("DVAI_REDLINE_ID_VERIFY", raising=False)
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_login_page_sends_to_redline_id(client, verify_server) -> None:  # noqa: F811
    resp = client.get("/login?next=http://127.0.0.1:5000/chat")
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("https://home.redline.surf/auth/?rd=https://dvai.home.redline.surf/login")


def test_login_page_with_redline_cookie_goes_to_next(client, verify_server) -> None:  # noqa: F811
    client.set_cookie("rl_id", "good", domain="localhost")
    resp = client.get("/login?next=http://evil.example/chat")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/chat")
    assert "evil" not in resp.headers["Location"]


def test_password_is_closed_while_redline_id_answers(client, verify_server) -> None:  # noqa: F811
    for resp in (client.get("/login?password=1"), client.post("/login?password=1", data={"password": "x"})):
        assert resp.status_code == 302
        assert resp.headers["Location"].startswith("https://home.redline.surf/auth/")
    with client.session_transaction() as sess:
        assert not sess.get("authenticated")


def test_password_form_opens_when_redline_id_is_down(client, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setenv("DVAI_REDLINE_ID_VERIFY", "http://127.0.0.1:9/auth/api/verify")
    assert client.get("/login").status_code == 200
