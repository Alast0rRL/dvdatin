# Тесты запускового баннера: печать не падает и показывает режим.

from __future__ import annotations

import pytest

from app.banner import print_banner
from app.config import AppConfig


def make_config(mode: str) -> AppConfig:
    """Минимальная конфигурация, как в остальных тестах (см. tests/test_collector.py)."""
    return AppConfig(
        telegram={"api_id": 123, "api_hash": "abc"},
        project={"mode": mode},
    )


class TestPrintBanner:
    @pytest.mark.parametrize("mode", ["OBSERVE", "SEMI_AUTO", "AUTO"])
    def test_prints_mode(self, capsys: pytest.CaptureFixture[str], mode: str) -> None:
        print_banner(make_config(mode), db_ok=True, session_status="OK")
        out = capsys.readouterr().out
        assert "Mode" in out
        assert mode in out

    def test_prints_database_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        print_banner(make_config("OBSERVE"), db_ok=False, session_status="нет сессии")
        out = capsys.readouterr().out
        assert "ERROR" in out
