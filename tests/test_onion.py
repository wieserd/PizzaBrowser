"""Tests for opt-in .onion (Tor) crawling policy and SSRF validation."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.crawler import is_onion_host, is_safe_crawl_target
from app.main import create_app

VALID_V3_ONION = "http://" + ("a" * 56) + ".onion/"
INVALID_V2_ONION = "http://" + ("a" * 16) + ".onion/"


def test_is_onion_host():
    assert is_onion_host("example.onion") is True
    assert is_onion_host("EXAMPLE.ONION") is True
    assert is_onion_host("example.com") is False
    assert is_onion_host("") is False


def test_onion_blocked_by_default():
    ok, reason = is_safe_crawl_target(VALID_V3_ONION)
    assert ok is False
    assert "disabled" in reason.lower()


def test_onion_v3_allowed_when_enabled():
    ok, reason = is_safe_crawl_target(VALID_V3_ONION, allow_onion=True)
    assert ok is True
    assert reason == ""


def test_onion_v2_or_malformed_rejected():
    ok, reason = is_safe_crawl_target(INVALID_V2_ONION, allow_onion=True)
    assert ok is False
    assert "invalid" in reason.lower()


def test_policy_toggle_and_crawl_gate(tmp_path):
    db_path = tmp_path / "onion_test.db"
    settings = AppSettings.from_env(db_path_override=db_path)
    app = create_app(settings, start_scheduler=False)
    headers = {"X-Admin-Token": settings.admin_pin}

    with TestClient(app) as client:
        # Default policy has enable_onion=False
        ov = client.get("/api/admin/overview", headers=headers)
        assert ov.status_code == 200
        assert ov.json()["policy"]["enable_onion"] is False

        # Crawl rejected while off
        r1 = client.post("/api/admin/crawl", headers=headers, json={"seed_url": VALID_V3_ONION})
        assert r1.status_code == 400

        # Toggle on
        upd = client.put(
            "/api/admin/policy",
            headers=headers,
            json={"enable_onion": True, "tor_socks_proxy": "socks5h://127.0.0.1:9050"},
        )
        assert upd.status_code == 200
        assert upd.json()["policy"]["enable_onion"] is True
        assert upd.json()["policy"]["tor_socks_proxy"] == "socks5h://127.0.0.1:9050"
