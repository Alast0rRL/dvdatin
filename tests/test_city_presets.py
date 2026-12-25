# Тесты пресетов городов и переключения города в веб-настройках.

from __future__ import annotations

import asyncio
from pathlib import Path

import yaml

from app.city_presets import CITY_PRESETS, apply_city_preset, detect_city_preset
from web.blueprints.settings import _update_filters_in_yaml


class TestApplyCityPreset:
    def test_applies_nefteyugansk_and_preserves_other_keys(self) -> None:
        raw = {
            "telegram": {"api_id": 1},
            "filters": {
                "age": {"min": 18, "max": 19},
                "city": {"allowed": ["Санкт-Петербург"], "nearby_km": 50},
            },
            "auto_actions": {
                "match_script": {"utc_offset_hours": 3, "silence_min": 1440},
                "nested": {"utc_offset_hours": 3},
            },
            "other": {"keep": True},
        }

        out = apply_city_preset(raw, "nefteyugansk")

        assert out is raw
        assert raw["filters"]["city"]["allowed"] == ["Нефтеюганск"]
        assert raw["filters"]["city"]["nearby_km"] == 70
        assert raw["filters"]["age"] == {"min": 18, "max": 19}
        assert raw["auto_actions"]["match_script"]["utc_offset_hours"] == 5
        assert raw["auto_actions"]["match_script"]["silence_min"] == 1440
        assert raw["auto_actions"]["nested"]["utc_offset_hours"] == 5
        assert raw["other"] == {"keep": True}
        assert raw["telegram"] == {"api_id": 1}

    def test_unknown_key_raises(self) -> None:
        try:
            apply_city_preset({"filters": {}}, "moscow")
        except ValueError as e:
            assert "moscow" in str(e)
        else:
            raise AssertionError("expected ValueError")

    def test_does_not_add_utc_offset_where_missing(self) -> None:
        raw = {"filters": {"city": {"allowed": ["Санкт-Петербург"]}}}
        apply_city_preset(raw, "nefteyugansk")
        assert "utc_offset_hours" not in raw
        assert "utc_offset_hours" not in raw["filters"]


class TestNorthPreset:
    def test_applies_north_and_ensures_utc_offsets(self) -> None:
        raw = apply_city_preset({}, "north")
        allowed = raw["filters"]["city"]["allowed"]
        assert "Сургут" in allowed
        assert "Нефтеюганск" in allowed
        assert raw["filters"]["city"]["nearby_km"] == 70
        assert raw["auto_actions"]["match_script"]["utc_offset_hours"] == 5
        assert raw["auto_actions"]["match_intro"]["folders"]["utc_offset_hours"] == 5

    def test_switch_back_to_spb_updates_utc_offsets(self) -> None:
        raw = apply_city_preset({}, "north")
        apply_city_preset(raw, "spb")
        assert raw["filters"]["city"]["allowed"] == ["Санкт-Петербург"]
        assert raw["auto_actions"]["match_script"]["utc_offset_hours"] == 3
        assert raw["auto_actions"]["match_intro"]["folders"]["utc_offset_hours"] == 3


class TestDetectCityPreset:
    def test_detects_both_presets(self) -> None:
        assert detect_city_preset(["Санкт-Петербург"]) == "spb"
        assert detect_city_preset(["Нефтеюганск"]) == "nefteyugansk"

    def test_detects_order_insensitive(self) -> None:
        # synthetic: same set
        assert detect_city_preset(list(reversed(CITY_PRESETS["spb"]["allowed"]))) == "spb"

    def test_detects_north_shuffled(self) -> None:
        allowed = list(CITY_PRESETS["north"]["allowed"])
        allowed[0], allowed[-1] = allowed[-1], allowed[0]
        allowed.reverse()
        assert detect_city_preset(allowed) == "north"

    def test_unknown_returns_none(self) -> None:
        assert detect_city_preset(["Москва"]) is None


class TestUpdateFiltersKeepsNearbyKm:
    def test_update_filters_in_yaml_keeps_nearby_km(self, tmp_path: Path) -> None:
        cfg = tmp_path / "config.yaml"
        cfg.write_text(
            yaml.dump(
                {
                    "filters": {
                        "age": {"min": 18, "max": 19},
                        "city": {"allowed": ["Санкт-Петербург"], "nearby_km": 70},
                    },
                    "project": {"mode": "SEMI_AUTO"},
                },
                allow_unicode=True,
            ),
            encoding="utf-8",
        )

        _update_filters_in_yaml(cfg, 20, 25, ["Нефтеюганск", "Сургут"])

        raw = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        assert raw["filters"]["age"] == {"min": 20, "max": 25}
        assert raw["filters"]["city"]["allowed"] == ["Нефтеюганск", "Сургут"]
        assert raw["filters"]["city"]["nearby_km"] == 70
        assert raw["project"]["mode"] == "SEMI_AUTO"


class TestCityPresetWebRoute:
    def test_post_settings_city_applies_preset(self, tmp_path: Path) -> None:
        from werkzeug.security import generate_password_hash

        from web import create_app
        from web.config import WebConfig
        from web.db import SyncDB
        from database.database import Database

        db_path = tmp_path / "test_web.db"
        db = Database(path=db_path)
        loop = asyncio.get_event_loop()
        loop.run_until_complete(db.connect())

        config_path = tmp_path / "config.yaml"
        config_path.write_text(
            yaml.dump(
                {
                    "project": {"mode": "SEMI_AUTO"},
                    "filters": {
                        "age": {"min": 18, "max": 19},
                        "city": {"allowed": ["Санкт-Петербург"], "nearby_km": 50},
                    },
                    "auto_actions": {"match_script": {"utc_offset_hours": 3}},
                },
                allow_unicode=True,
            ),
            encoding="utf-8",
        )

        web_cfg = WebConfig(
            secret_key="test-secret-key",
            password_hash=generate_password_hash("testpass"),
            host="127.0.0.1",
            port=5000,
            debug=True,
        )
        app = create_app(web_cfg)
        app.config["SYNC_DB"] = SyncDB(db_path)
        app.config["CONFIG_PATH"] = config_path
        app.config["TESTING"] = True
        try:
            with app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["authenticated"] = True
                    token = "csrf-test-token"
                    sess["_csrf_token"] = token

                resp = client.post(
                    "/settings/city",
                    data={"csrf_token": token, "city_preset": "nefteyugansk"},
                    follow_redirects=True,
                )
                assert resp.status_code == 200

            raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            assert raw["filters"]["city"]["allowed"] == ["Нефтеюганск"]
            assert raw["filters"]["city"]["nearby_km"] == 70
            assert raw["auto_actions"]["match_script"]["utc_offset_hours"] == 5
            assert raw["filters"]["age"] == {"min": 18, "max": 19}
            assert raw["project"]["mode"] == "SEMI_AUTO"
        finally:
            loop.run_until_complete(db.close())
