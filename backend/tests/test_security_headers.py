"""Security headers (plan 21 Phase 3 — new coverage).

Study previously served NO response hardening (CORS + the WS-Origin
gate only). These cases pin the kit's `SecurityHeadersMiddleware` with
study's policy: the family baseline on every response (H1), the
web/desktop CSP split gated by the server-set HttpOnly desktop CSP
marker cookie bound to the live boot/session (H2), and headers on the
SPA static mount too (H3). Contract cases 20 + 21.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import AnonymousTestClient
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.contract  # identity-auth §18 cases 20 + 21 (plan 21)

WEB_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline';"
    " script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; font-src 'self' data:;"
    " object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
)
DESKTOP_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline';"
    " script-src 'self' 'unsafe-eval'; connect-src 'self'; font-src 'self' data:;"
    " object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
)


def _assert_baseline(headers: dict[str, str]) -> None:
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "object-src 'none'" in headers["content-security-policy"]
    assert "base-uri 'self'" in headers["content-security-policy"]
    # HSTS stays at the nginx layer (ADR-0005) — never app-level here.
    assert "strict-transport-security" not in headers


def test_spa_index_has_no_inline_scripts() -> None:
    """A strict `script-src 'self'` blocks inline scripts; the theme boot
    lives in `frontend/public/theme-boot.js` instead."""
    html = (Path(__file__).resolve().parents[2] / "frontend" / "index.html").read_text()
    assert "<script>" not in html
    assert 'src="/theme-boot.js"' in html


def test_every_api_response_carries_the_family_baseline(client: TestClient) -> None:
    """H1: any authenticated API response — the middleware runs on the
    whole HTTP surface."""
    response = client.get("/api/v1/profiles")
    assert response.status_code == 200
    _assert_baseline(dict(response.headers))


def test_web_csp_is_strict_and_byte_stable(client: TestClient) -> None:
    """H2 (web half): `script-src 'self'`, no eval — and the byte-exact
    family template (career's rule, family law)."""
    response = client.get("/api/v1/profiles")
    assert response.headers["content-security-policy"] == WEB_CSP
    assert " 'unsafe-eval'" not in response.headers["content-security-policy"]


def test_shell_shaped_query_never_unlocks_eval(client: TestClient) -> None:
    """H2: a query marker is not the CSP credential and stays on the web CSP."""
    for query in ("?" + "shell=", "?" + "shell=not-the-secret", "?" + "shell=0"):
        response = client.get(f"/api/v1/profiles{query}")
        assert response.headers["content-security-policy"] == WEB_CSP


def test_valid_shell_marker_unlocks_the_desktop_csp(desktop_client: TestClient) -> None:
    """H2 (desktop half): the server-set HttpOnly marker cookie bound to the
    live shell/session gets the eval-capable variant; a missing or stale
    marker (or a query-shaped marker) stays strict."""
    from typing import Any, cast

    desktop_any = cast(Any, desktop_client)
    app = desktop_any.app
    kit = app.state.auth
    response = desktop_client.get("/api/v1/profiles")
    assert response.headers["content-security-policy"] == DESKTOP_CSP
    _assert_baseline(dict(response.headers))
    shell = kit.shell_bootstrap.shell_token_value
    marker = kit.shell_bootstrap.marker_token_value
    missing_marker = AnonymousTestClient(
        app,
        headers={
            "Cookie": f"{desktop_any.session_cookie}; sa_shell={shell}",
            "X-Profile-Id": desktop_client.headers["X-Profile-Id"],
        },
    )
    strict = missing_marker.get("/api/v1/profiles?" + "shell=not-the-marker")
    assert strict.headers["content-security-policy"] == WEB_CSP
    stale_marker = AnonymousTestClient(
        app,
        headers={
            "Cookie": (
                f"{desktop_any.session_cookie}; sa_shell={shell}; sa_desktop_csp=not-the-marker"
            ),
            "X-Profile-Id": desktop_client.headers["X-Profile-Id"],
        },
    )
    stale_response = stale_marker.get("/api/v1/profiles")
    assert stale_response.headers["content-security-policy"] == WEB_CSP
    assert any(
        line.startswith("sa_desktop_csp=") and "max-age=0" in line.lower()
        for line in stale_response.headers.get_list("set-cookie")
    )
    kit.shell_bootstrap.rotate_boot()
    expired_boot = AnonymousTestClient(
        app,
        headers={
            "Cookie": (f"{desktop_any.session_cookie}; sa_shell={shell}; sa_desktop_csp={marker}"),
            "X-Profile-Id": desktop_client.headers["X-Profile-Id"],
        },
    )
    assert expired_boot.get("/api/v1/health").headers["content-security-policy"] == WEB_CSP


def test_refusal_responses_carry_baseline_headers(raw_client: TestClient) -> None:
    session_refusal = raw_client.get("/api/v1/auth/me")
    assert session_refusal.status_code == 401
    _assert_baseline(dict(session_refusal.headers))
    route_class_refusal = raw_client.post(
        "/api/v1/auth/desktop/exchange", json={"code": "anything"}
    )
    assert route_class_refusal.status_code == 404
    _assert_baseline(dict(route_class_refusal.headers))


def test_shell_gate_refusals_are_headers_and_rate_accounted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nx_auth.instance import IdentityMode

    monkeypatch.setenv("SA_SHELL", "1")
    app = create_app(
        Settings(
            data_dir=tmp_path / "data",
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            identity_mode=IdentityMode.DESKTOP,
            shell_secret="test-shell-secret",
            ratelimit_default=2,
        )
    )
    with AnonymousTestClient(app) as _runner:
        client = AnonymousTestClient(
            app,
            base_url="http://127.0.0.1:8200",
            headers={
                "Host": "127.0.0.1:8200",
                "Origin": "http://127.0.0.1:8200",
            },
            client=("127.0.0.1", 50000),
        )
        for _ in range(2):
            refused = client.get("/api/v1/profiles")
            assert refused.status_code == 403
            _assert_baseline(dict(refused.headers))
        blocked = client.get("/api/v1/profiles")
        assert blocked.status_code == 429
        assert "retry-after" in blocked.headers
        _assert_baseline(dict(blocked.headers))


def test_headers_present_on_static_mounts_too(tmp_path: Path) -> None:
    """H3: the SPA shell and its assets get the same hardening — the
    middleware wraps the mounted static files, not just API routes
    (static paths sit outside session enforcement, no session needed)."""
    spa = tmp_path / "spa"
    (spa / "assets").mkdir(parents=True)
    (spa / "index.html").write_text("<html><body>study</body></html>")
    (spa / "assets" / "app.js").write_text("console.log('spa')")

    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=spa,
            log_level="WARNING",
            app_env="test",
        )
    )
    with TestClient(app) as client:
        for path in ("/", "/assets/app.js"):
            response = client.get(path)
            assert response.status_code == 200, path
            _assert_baseline(dict(response.headers))
            assert response.headers["content-security-policy"] == WEB_CSP, path
