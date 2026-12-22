"""Tests for no-code Appearance & Branding endpoints, logo uploads, and custom CSS."""

import base64

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.main import create_app

# Valid 1x1 transparent PNG
_SAMPLE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _make_client(tmp_path) -> TestClient:
    settings = AppSettings(
        db_path=tmp_path / "branding_test.db",
        admin_pin="brand-pin",
        brave_api_key="",
        mojeek_api_key="",
        searxng_url="",
        host="127.0.0.1",
        port=8000,
    )
    return TestClient(create_app(settings))


def test_public_branding_and_static_assets(tmp_path):
    with _make_client(tmp_path) as client:
        assert client.get("/static/branding.js").status_code == 200
        root = client.get("/")
        admin = client.get("/admin")
        assert "/static/branding.js" in root.text
        assert "/api/branding/custom.css" in root.text
        assert "tab-branding" in admin.text

        pub = client.get("/api/branding")
        assert pub.status_code == 200
        app_cfg = pub.json()["appearance"]
        assert app_cfg["primary_color"] == "#d9381e"
        assert "custom_css" not in app_cfg
        assert app_cfg["has_custom_css"] is False

        css = client.get("/api/branding/custom.css")
        assert css.status_code == 200
        assert "text/css" in css.headers["content-type"]
        assert css.headers.get("x-content-type-options") == "nosniff"


def test_admin_branding_update_validation_and_reset(tmp_path):
    with _make_client(tmp_path) as client:
        assert client.get("/api/admin/branding").status_code == 401
        headers = {"X-Admin-Token": "brand-pin"}

        admin_get = client.get("/api/admin/branding", headers=headers)
        assert admin_get.status_code == 200
        assert "forest_green" in admin_get.json()["presets"]

        # Reject invalid hex color
        bad_put = client.put(
            "/api/admin/branding",
            headers=headers,
            json={"primary_color": "red;body{display:none}"},
        )
        assert bad_put.status_code == 400

        # Valid update persists and appears in public /api/branding + custom.css
        ok_put = client.put(
            "/api/admin/branding",
            headers=headers,
            json={
                "site_name": "Northside Academy Search",
                "preset": "forest_green",
                "primary_color": "#047857",
                "corner_style": "pill",
                "density": "compact",
                "show_privacy_badges": False,
                "quick_topics": ["Biology", "World History"],
                "custom_css": ".result-card { border-width: 2px; }</style><script>alert(1)</script>",
            },
        )
        assert ok_put.status_code == 200
        updated = ok_put.json()["appearance"]
        assert updated["site_name"] == "Northside Academy Search"
        assert updated["corner_style"] == "pill"
        assert updated["density"] == "compact"
        assert updated["quick_topics"] == ["Biology", "World History"]
        assert "</style" not in updated["custom_css"].lower()

        pub = client.get("/api/branding").json()["appearance"]
        assert pub["site_name"] == "Northside Academy Search"
        assert pub["has_custom_css"] is True

        css_resp = client.get("/api/branding/custom.css")
        assert ".result-card { border-width: 2px; }" in css_resp.text

        # Reset restores defaults
        reset_resp = client.post("/api/admin/branding/reset", headers=headers)
        assert reset_resp.status_code == 200
        assert reset_resp.json()["appearance"]["site_name"] == "Pizza Browser"
        assert reset_resp.json()["appearance"]["primary_color"] == "#d9381e"


def test_logo_upload_validation_serving_and_deletion(tmp_path):
    with _make_client(tmp_path) as client:
        headers = {"X-Admin-Token": "brand-pin"}

        # Before upload -> 404
        assert client.get("/api/branding/logo").status_code == 404

        # Reject SVG/HTML payload masquerading as image
        svg_b64 = base64.b64encode(b"<svg onload=alert(1)></svg>").decode("ascii")
        bad_logo = client.post(
            "/api/admin/branding/logo",
            headers=headers,
            json={
                "filename": "evil.svg",
                "content_type": "image/svg+xml",
                "data_base64": svg_b64,
            },
        )
        assert bad_logo.status_code == 400

        # Reject oversized (> 1 MB) payload
        oversized_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 1_100_000).decode(
            "ascii"
        )
        big_logo = client.post(
            "/api/admin/branding/logo",
            headers=headers,
            json={
                "filename": "huge.png",
                "content_type": "image/png",
                "data_base64": oversized_b64,
            },
        )
        assert big_logo.status_code == 400

        # Valid PNG upload succeeds and serves cleanly
        ok_logo = client.post(
            "/api/admin/branding/logo",
            headers=headers,
            json={
                "filename": "school.png",
                "content_type": "image/png",
                "data_base64": f"data:image/png;base64,{_SAMPLE_PNG_B64}",
            },
        )
        assert ok_logo.status_code == 200
        assert ok_logo.json()["logo_url"].startswith("/api/branding/logo")

        served = client.get("/api/branding/logo")
        assert served.status_code == 200
        assert served.headers["content-type"] == "image/png"
        assert served.headers.get("x-content-type-options") == "nosniff"
        assert served.content.startswith(b"\x89PNG\r\n\x1a\n")

        # Delete logo removes file and clears logo_url
        del_resp = client.delete("/api/admin/branding/logo", headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json()["appearance"]["logo_url"] == ""
        assert client.get("/api/branding/logo").status_code == 404
