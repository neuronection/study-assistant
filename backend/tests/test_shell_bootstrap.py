"""Auth-kit cookie shell bootstrap and refresh-origin route rules (plan 258 T3.4s)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import AnonymousTestClient
from fastapi.testclient import TestClient
from nx_auth.instance import IdentityMode
from nx_auth.passwords import hash_password
from nx_auth.testing import csrf_headers

from app.core.config import Settings
from app.main import create_app

LOOPBACK = "http://127.0.0.1:8200"
PASSWORD = "correct-horse-battery"


def _settings(tmp_path: Path, name: str, **overrides: object) -> Settings:
    base = tmp_path / name
    base.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=base / "data",
        config_dir=base / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        ratelimit_auth=1000,
        ratelimit_auth_email=1000,
        **overrides,  # type: ignore[arg-type]
    )


def _desktop_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    name: str = "desktop",
    auth_mode: str = "open",
    **overrides: object,
) -> Any:
    monkeypatch.setenv("SA_SHELL", "1")
    return create_app(
        _settings(
            tmp_path,
            name,
            identity_mode=IdentityMode.DESKTOP,
            auth_mode=auth_mode,
            shell_secret="test-shell-secret",
            **overrides,
        )
    )


def _server_app(tmp_path: Path, *, name: str = "server", **overrides: object) -> Any:
    return create_app(
        _settings(
            tmp_path,
            name,
            identity_mode=IdentityMode.SERVER,
            auth_mode="authenticated",
            **overrides,
        )
    )


def _loopback(
    app: Any,
    *,
    origin: str | None = LOOPBACK,
    host: str = "127.0.0.1:8200",
    peer: tuple[str, int] = ("127.0.0.1", 50000),
    base_url: str = LOOPBACK,
    headers: dict[str, str] | None = None,
) -> TestClient:
    merged = {"Host": host, **(headers or {})}
    if origin is not None:
        merged.setdefault("Origin", origin)
    return AnonymousTestClient(
        app,
        base_url=base_url,
        headers=merged,
        client=peer,
    )


def _set_cookie_lines(response: Any, name: str) -> list[str]:
    return [line for line in response.headers.get_list("set-cookie") if line.startswith(f"{name}=")]


def _assert_cleared(response: Any, name: str) -> None:
    lines = _set_cookie_lines(response, name)
    assert any("max-age=0" in line.lower() for line in lines), (name, lines)


def _has_desktop_csp(response: Any) -> bool:
    csp = response.headers["content-security-policy"]
    return "script-src 'self' 'unsafe-eval'" in csp


def _exchange(
    client: TestClient,
    app: Any,
    *,
    code: str | None = None,
    url: str = "/api/v1/auth/desktop/exchange",
) -> Any:
    payload = {"code": code if code is not None else app.state.auth.issue_shell_code()}
    return client.post(url, json=payload)


def _register_desktop(client: TestClient, email: str = "owner@test.local") -> Any:
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD},
        headers={"Origin": LOOPBACK},
    )


def test_desktop_exchange_positive_and_negative_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = _desktop_app(tmp_path, monkeypatch)
    with AnonymousTestClient(app) as _runner:
        caplog.set_level(logging.DEBUG)
        loopback = _loopback(app, headers={"Sec-Fetch-Site": "same-origin"})
        code = app.state.auth.issue_shell_code()
        exchanged = loopback.post(
            "/api/v1/auth/desktop/exchange",
            json={"code": code},
            headers={"Origin": LOOPBACK, "Sec-Fetch-Site": "same-origin"},
        )
        assert exchanged.status_code == 200, exchanged.text
        assert exchanged.headers["cache-control"] == "no-store"
        assert loopback.cookies.get("sa_access")
        assert loopback.cookies.get("sa_shell")
        assert loopback.cookies.get("sa_desktop_csp")
        assert code not in exchanged.text
        assert code not in str(exchanged.headers)
        assert "location" not in exchanged.headers
        assert code not in caplog.text

        replay = _loopback(app).post("/api/v1/auth/desktop/exchange", json={"code": code})
        assert replay.status_code in {401, 403}
        fresh = _loopback(app)
        assert (
            fresh.post(
                "/api/v1/auth/desktop/exchange",
                json={"code": "wrong-code"},
                headers={"Origin": LOOPBACK},
            ).status_code
            == 401
        )
        assert (
            fresh.post(
                "/api/v1/auth/desktop/exchange",
                json={},
                headers={"Origin": LOOPBACK},
            ).status_code
            == 401
        )

        store = app.state.auth.shell_bootstrap
        now = [100.0]
        original_clock = store._clock
        store._clock = lambda: now[0]
        expired_code = store.issue_code()
        now[0] += store.ttl_seconds + 1.0
        expired = _loopback(app).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": expired_code},
            headers={"Origin": LOOPBACK},
        )
        store._clock = original_clock
        assert expired.status_code in {401, 403}

        for origin in (
            "https://evil.example",
            "null",
            "http://127.0.0.1:9999",
            "https://127.0.0.1:8200",
            "http://localhost:8200",
        ):
            denied = _loopback(app).post(
                "/api/v1/auth/desktop/exchange",
                json={"code": app.state.auth.issue_shell_code()},
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            )
            assert denied.status_code == 403, origin

        browser_no_origin = _loopback(app, origin=None).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": app.state.auth.issue_shell_code()},
            headers={"Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin"},
        )
        assert browser_no_origin.status_code == 403

        host_rebound = _loopback(
            app,
            host="192.0.2.10:8200",
            origin=LOOPBACK,
        ).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": app.state.auth.issue_shell_code()},
        )
        assert host_rebound.status_code == 403
        remote_peer = _loopback(app, peer=("203.0.113.9", 50000)).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": app.state.auth.issue_shell_code()},
        )
        assert remote_peer.status_code == 403
        cross_site = _loopback(app).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": app.state.auth.issue_shell_code()},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert cross_site.status_code == 403

        non_json = _loopback(app).post(
            "/api/v1/auth/desktop/exchange",
            content=b"code=x",
            headers={"Content-Type": "text/plain", "Origin": LOOPBACK},
        )
        assert non_json.status_code == 415
        query_code = _loopback(app).post(
            f"/api/v1/auth/desktop/exchange?code={app.state.auth.issue_shell_code()}",
            json={"code": "x"},
            headers={"Origin": LOOPBACK},
        )
        assert query_code.status_code == 403
        get_route = _loopback(app).get("/api/v1/auth/desktop/exchange")
        assert get_route.status_code in {403, 405}

        boot_code = app.state.auth.issue_shell_code()
        app.state.auth.shell_bootstrap.rotate_boot()
        stale_boot = _loopback(app).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": boot_code},
            headers={"Origin": LOOPBACK},
        )
        assert stale_boot.status_code in {401, 403}


def test_retired_header_and_query_never_bypass_shell_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _desktop_app(
        tmp_path,
        monkeypatch,
        name="retired",
        auth_mode="authenticated",
    )
    with AnonymousTestClient(app) as _runner:
        loopback = _loopback(app)
        registered = _register_desktop(loopback)
        assert registered.status_code == 201, registered.text
        access = loopback.cookies.get("sa_access")
        csrf = loopback.cookies.get("sa_csrf")
        assert access and csrf
        legacy_header = "X-" + "Shell-Token"
        session_only = AnonymousTestClient(
            app,
            base_url=LOOPBACK,
            headers={
                "Host": "127.0.0.1:8200",
                "Origin": LOOPBACK,
                "Cookie": f"sa_access={access}; sa_csrf={csrf}",
                legacy_header: "anything",
            },
            client=("127.0.0.1", 50000),
        )
        denied = session_only.get("/api/v1/auth/me")
        assert denied.status_code == 403
        query = "/api/v1/auth/me?" + "shell=" + "anything"
        assert session_only.get(query).status_code == 403


def test_desktop_exchange_404_before_cookie_checks_and_open_403(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _server_app(
        tmp_path,
        name="server",
        public_url="https://example.com/",
        cookie_secure=False,
        setup_token="test-setup-token",
        setup_token_expires_at=datetime.now(UTC) + timedelta(days=1),
        registration_closed_after_setup=False,
    )
    with AnonymousTestClient(server) as _runner:
        raw = AnonymousTestClient(server, headers={"X-Setup-Token": "test-setup-token"})
        registered = raw.post(
            "/api/v1/auth/register",
            json={"email": "server@study.local", "password": PASSWORD},
        )
        assert registered.status_code == 201, registered.text
        assert raw.cookies.get("sa_access") and raw.cookies.get("sa_refresh")
        assert (
            raw.post(
                "/api/v1/auth/desktop/exchange",
                json={"code": server.state.auth.issue_shell_code()},
                headers={"Origin": "https://example.com"},
            ).status_code
            == 404
        )
        assert (
            raw.post(
                "/api/v1/auth/desktop/exchange",
                content=b"not-json",
                headers={"Content-Type": "text/plain", "Origin": "https://evil.example"},
            ).status_code
            == 404
        )
        assert raw.post("/api/v1/auth/desktop/exchange").status_code == 404

    authenticated = _desktop_app(
        tmp_path,
        monkeypatch,
        name="auth-desktop",
        auth_mode="authenticated",
    )
    with AnonymousTestClient(authenticated) as _runner:
        loopback = _loopback(authenticated)
        registered = _register_desktop(loopback)
        assert registered.status_code == 201, registered.text
        assert loopback.cookies.get("sa_access") and loopback.cookies.get("sa_refresh")
        assert (
            loopback.post(
                "/api/v1/auth/desktop/exchange",
                json={"code": authenticated.state.auth.issue_shell_code()},
                headers={"Origin": LOOPBACK},
            ).status_code
            == 404
        )
        assert (
            loopback.post(
                "/api/v1/auth/desktop/exchange",
                content=b"not-json",
                headers={"Content-Type": "text/plain", "Origin": "https://evil.example"},
            ).status_code
            == 404
        )
        assert loopback.post("/api/v1/auth/desktop/exchange").status_code == 404

    open_app = _desktop_app(tmp_path, monkeypatch, name="open-desktop")
    with AnonymousTestClient(open_app) as _runner:
        owner_client = _loopback(open_app)
        first = _exchange(owner_client, open_app)
        assert first.status_code == 200, first.text
        access_before = owner_client.cookies.get("sa_access")
        assert access_before
        again = _exchange(owner_client, open_app)
        assert again.status_code == 403
        assert owner_client.cookies.get("sa_access") == access_before
        assert not any(
            "max-age=0" in line.lower() and line.startswith("sa_access=")
            for line in again.headers.get_list("set-cookie")
        )

        stale = _loopback(open_app, origin=LOOPBACK)
        stale.cookies.set("sa_access", "stale-access")
        stale.cookies.set("sa_refresh", "stale-refresh")
        stale_response = _exchange(stale, open_app)
        assert stale_response.status_code == 200, stale_response.text
        _assert_cleared(stale_response, "sa_access")
        _assert_cleared(stale_response, "sa_refresh")

        stale_bad_origin = _loopback(open_app, origin="https://evil.example")
        stale_bad_origin.cookies.set("sa_access", "stale-access")
        stale_bad_origin.cookies.set("sa_refresh", "stale-refresh")
        denied = stale_bad_origin.post(
            "/api/v1/auth/desktop/exchange",
            json={"code": "x"},
            headers={"Origin": "https://evil.example"},
        )
        assert denied.status_code == 403
        _assert_cleared(denied, "sa_access")
        _assert_cleared(denied, "sa_refresh")

        valid_plus_stale = _loopback(open_app)
        first_valid = _exchange(valid_plus_stale, open_app)
        assert first_valid.status_code == 200
        valid_access = valid_plus_stale.cookies.get("sa_access")
        assert valid_access
        valid_plus_stale.cookies.set("sa_refresh", "stale-refresh")
        mixed = _exchange(valid_plus_stale, open_app)
        assert mixed.status_code == 403
        _assert_cleared(mixed, "sa_refresh")
        assert not any(
            "max-age=0" in line.lower() and line.startswith("sa_access=")
            for line in mixed.headers.get_list("set-cookie")
        )
        assert valid_plus_stale.cookies.get("sa_access") == valid_access

        open_app.state.auth.users.create(
            email="password@study.local",
            password_hash=hash_password(PASSWORD),
        )
        refresh_client = _loopback(open_app)
        login = refresh_client.post(
            "/api/v1/auth/login",
            json={"email": "password@study.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert login.status_code == 200, login.text
        refresh_before = refresh_client.cookies.get("sa_refresh")
        login_access_before = refresh_client.cookies.get("sa_access")
        assert refresh_before and login_access_before
        refresh_denied = _exchange(refresh_client, open_app)
        assert refresh_denied.status_code == 403
        assert refresh_client.cookies.get("sa_refresh") == refresh_before
        assert refresh_client.cookies.get("sa_access") == login_access_before


def test_shell_exchange_rearm_and_csrf_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_app = _desktop_app(tmp_path, monkeypatch, name="open-shell")
    with AnonymousTestClient(open_app) as _runner:
        loopback = _loopback(open_app)
        code = open_app.state.auth.issue_shell_code()
        armed = loopback.post(
            "/api/v1/shell/exchange",
            json={"code": code},
            headers={"Origin": LOOPBACK},
        )
        assert armed.status_code == 200, armed.text
        assert armed.headers["cache-control"] == "no-store"
        assert loopback.cookies.get("sa_shell")
        assert loopback.cookies.get("sa_desktop_csp")
        assert loopback.cookies.get("sa_access") is None
        assert loopback.cookies.get("sa_refresh") is None
        assert loopback.cookies.get("sa_csrf") is None
        replay = _loopback(open_app).post(
            "/api/v1/shell/exchange",
            json={"code": code},
            headers={"Origin": LOOPBACK},
        )
        assert replay.status_code == 401

    auth_app = _desktop_app(
        tmp_path,
        monkeypatch,
        name="auth-shell",
        auth_mode="authenticated",
    )
    with AnonymousTestClient(auth_app) as _runner:
        client = _loopback(auth_app)
        registered = _register_desktop(client)
        assert registered.status_code == 201, registered.text
        access_before = client.cookies.get("sa_access")
        refresh_before = client.cookies.get("sa_refresh")
        assert access_before and refresh_before
        csrf = csrf_headers(client, auth_app.state.auth.config)
        rearmed = client.post(
            "/api/v1/shell/exchange",
            json={"code": auth_app.state.auth.issue_shell_code()},
            headers={"Origin": LOOPBACK, **csrf},
        )
        assert rearmed.status_code == 200, rearmed.text
        assert client.cookies.get("sa_access") == access_before
        assert client.cookies.get("sa_refresh") == refresh_before

        missing_csrf = _loopback(auth_app)
        missing_csrf.cookies.set("sa_access", access_before)
        missing_csrf.cookies.set("sa_csrf", csrf["X-CSRF-Token"])
        no_echo = missing_csrf.post(
            "/api/v1/shell/exchange",
            json={"code": auth_app.state.auth.issue_shell_code()},
            headers={"Origin": LOOPBACK},
        )
        assert no_echo.status_code == 403
        wrong_echo = missing_csrf.post(
            "/api/v1/shell/exchange",
            json={"code": auth_app.state.auth.issue_shell_code()},
            headers={"Origin": LOOPBACK, "X-CSRF-Token": "wrong"},
        )
        assert wrong_echo.status_code == 403
        cookie_only = missing_csrf.post(
            "/api/v1/shell/exchange",
            json={},
            headers={"Origin": LOOPBACK, "X-CSRF-Token": csrf["X-CSRF-Token"]},
        )
        assert cookie_only.status_code in {401, 403}

        invalid_session = _loopback(auth_app)
        invalid_session.cookies.set("sa_access", "invalid-session")
        invalid_session.cookies.set("sa_csrf", "proof")
        invalid = invalid_session.post(
            "/api/v1/shell/exchange",
            json={"code": auth_app.state.auth.issue_shell_code()},
            headers={"Origin": LOOPBACK, "X-CSRF-Token": "proof"},
        )
        assert invalid.status_code == 403

        cross_origin = _loopback(auth_app, origin="https://evil.example")
        cross_origin.cookies.set("sa_access", access_before)
        cross_origin.cookies.set("sa_csrf", csrf["X-CSRF-Token"])
        denied = cross_origin.post(
            "/api/v1/shell/exchange",
            json={"code": auth_app.state.auth.issue_shell_code()},
            headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf["X-CSRF-Token"]},
        )
        assert denied.status_code == 403

        prelogin = _loopback(auth_app)
        pre_armed = prelogin.post(
            "/api/v1/shell/exchange",
            json={"code": auth_app.state.auth.issue_shell_code()},
            headers={"Origin": LOOPBACK},
        )
        assert pre_armed.status_code == 200
        assert prelogin.cookies.get("sa_access") is None
        assert prelogin.cookies.get("sa_refresh") is None
        assert prelogin.cookies.get("sa_shell")


def test_login_refresh_logout_restart_rearm_and_csp_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _desktop_app(
        tmp_path,
        monkeypatch,
        name="lifecycle",
        auth_mode="authenticated",
    )
    with AnonymousTestClient(app) as _runner:
        client = _loopback(app)
        registered = _register_desktop(client)
        assert registered.status_code == 201, registered.text
        for line in _set_cookie_lines(registered, "sa_shell") + _set_cookie_lines(
            registered, "sa_desktop_csp"
        ):
            lowered = line.lower()
            assert "httponly" in lowered
            assert "samesite=strict" in lowered
            assert "path=/" in lowered
            assert "max-age" not in lowered
        assert client.get("/api/v1/auth/me").status_code == 200
        assert _has_desktop_csp(client.get("/api/v1/health"))

        relogin = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@test.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert relogin.status_code == 200, relogin.text
        assert client.cookies.get("sa_shell")
        assert client.cookies.get("sa_desktop_csp")

        refreshed = client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": LOOPBACK},
        )
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.headers["cache-control"] == "no-store"
        assert client.cookies.get("sa_shell")
        assert client.cookies.get("sa_desktop_csp")
        assert client.get("/api/v1/auth/me").status_code == 200

        marker_before_logout = client.cookies.get("sa_desktop_csp")
        assert marker_before_logout
        out = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": LOOPBACK, **csrf_headers(client, app.state.auth.config)},
        )
        assert out.status_code == 200
        for name in ("sa_access", "sa_refresh", "sa_csrf", "sa_shell", "sa_desktop_csp"):
            _assert_cleared(out, name)
        retained_marker = AnonymousTestClient(
            app,
            headers={"Cookie": f"sa_desktop_csp={marker_before_logout}"},
        )
        assert not _has_desktop_csp(retained_marker.get("/api/v1/health"))

        login_again = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@test.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert login_again.status_code == 200, login_again.text
        out_all = client.post(
            "/api/v1/auth/logout-all",
            headers={"Origin": LOOPBACK, **csrf_headers(client, app.state.auth.config)},
        )
        assert out_all.status_code == 200
        _assert_cleared(out_all, "sa_shell")
        _assert_cleared(out_all, "sa_desktop_csp")

        login_restart = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@test.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert login_restart.status_code == 200, login_restart.text
        old_shell = client.cookies.get("sa_shell")
        old_marker = client.cookies.get("sa_desktop_csp")
        assert old_shell and old_marker
        app.state.auth.shell_bootstrap.rotate_boot()
        refused = client.get("/api/v1/auth/me")
        assert refused.status_code == 403
        _assert_cleared(refused, "sa_shell")
        _assert_cleared(refused, "sa_desktop_csp")
        rearmed = client.post(
            "/api/v1/auth/login",
            json={"email": "owner@test.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert rearmed.status_code == 200, rearmed.text
        assert client.cookies.get("sa_shell") not in (None, old_shell)
        assert client.cookies.get("sa_desktop_csp") not in (None, old_marker)
        assert client.get("/api/v1/auth/me").status_code == 200

        live_marker = client.cookies.get("sa_desktop_csp")
        assert live_marker
        assert _has_desktop_csp(client.get("/api/v1/health"))
        user = app.state.auth.users.get_by_email("owner@test.local")
        assert user is not None
        app.state.auth.users.bump_token_version(user.id)
        assert not _has_desktop_csp(client.get("/api/v1/health"))
        retained_live = AnonymousTestClient(
            app,
            headers={"Cookie": f"sa_desktop_csp={live_marker}"},
        )
        assert not _has_desktop_csp(retained_live.get("/api/v1/health"))


def test_open_desktop_restart_rearms_shell_with_valid_access_cookie(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _desktop_app(
        tmp_path,
        monkeypatch,
        name="open-restart",
        auth_mode="open",
    )
    with AnonymousTestClient(app) as _runner:
        client = _loopback(app)
        exchanged = _exchange(client, app)
        assert exchanged.status_code == 200, exchanged.text
        owner = exchanged.json()
        access = client.cookies.get("sa_access")
        csrf = client.cookies.get("sa_csrf")
        assert access and csrf
        app.state.auth.shell_bootstrap.rotate_boot()
        refused = client.get("/api/v1/auth/me")
        assert refused.status_code == 403
        _assert_cleared(refused, "sa_shell")
        _assert_cleared(refused, "sa_desktop_csp")
        assert client.cookies.get("sa_access") == access

        exchange_code = app.state.auth.issue_shell_code()
        already_authenticated = client.post(
            "/api/v1/auth/desktop/exchange",
            json={"code": exchange_code},
            headers={"Origin": LOOPBACK},
        )
        assert already_authenticated.status_code == 403
        assert client.cookies.get("sa_access") == access

        bad_rearm = client.post(
            "/api/v1/shell/exchange",
            json={"code": "wrong-code"},
            headers={"Origin": LOOPBACK, "X-CSRF-Token": csrf},
        )
        assert bad_rearm.status_code in {401, 403}
        assert client.get("/api/v1/auth/me").status_code == 403

        rearm_code = app.state.auth.issue_shell_code()
        rearm = client.post(
            "/api/v1/shell/exchange",
            json={"code": rearm_code},
            headers={"Origin": LOOPBACK, "X-CSRF-Token": csrf},
        )
        assert rearm.status_code == 200, rearm.text
        assert rearm.headers["cache-control"] == "no-store"
        assert _set_cookie_lines(rearm, "sa_shell")
        assert _set_cookie_lines(rearm, "sa_desktop_csp")
        assert client.cookies.get("sa_access") == access
        assert client.cookies.get("sa_csrf") == csrf
        assert client.cookies.get("sa_refresh") is None
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["id"] == owner["id"]


def test_browser_entrypoint_fresh_profile_is_loginable_without_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.auth.stores import StudyInstanceStore
    from app.local import configure_browser_entrypoint

    env: dict[str, str] = {}
    configure_browser_entrypoint(env)
    assert env == {
        "SA_AUTH_MODE": "authenticated",
        "SA_BROWSER_ENTRYPOINT": "1",
    }
    monkeypatch.delenv("SA_AUTH_MODE", raising=False)
    monkeypatch.setenv("SA_BROWSER_ENTRYPOINT", env["SA_BROWSER_ENTRYPOINT"])
    monkeypatch.setenv("SA_SHELL", "1")
    app = create_app(
        _settings(
            tmp_path,
            "browser-fresh",
            identity_mode=IdentityMode.DESKTOP,
            shell_secret="test-shell-secret",
        )
    )
    with AnonymousTestClient(app) as _runner:
        assert StudyInstanceStore(app.state.session_factory).get("auth_mode") == "authenticated"
        client = _loopback(app)
        assert client.get("/api/v1/auth/me").status_code == 403
        registered = client.post(
            "/api/v1/auth/register",
            json={"email": "browser@study.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert registered.status_code == 201, registered.text
        assert registered.json()["is_admin"] is True
        assert client.cookies.get("sa_access")
        assert client.cookies.get("sa_shell")
        assert client.cookies.get("sa_desktop_csp")
        assert client.get("/api/v1/auth/me").status_code == 200

        login_client = _loopback(app)
        login = login_client.post(
            "/api/v1/auth/login",
            json={"email": "browser@study.local", "password": PASSWORD},
            headers={"Origin": LOOPBACK},
        )
        assert login.status_code == 200, login.text
        assert login_client.get("/api/v1/auth/me").status_code == 200


def _data_snapshot(data_dir: Path) -> dict[str, str]:
    import hashlib

    snapshot: dict[str, str] = {}
    for path in sorted(data_dir.rglob("*")):
        relative = str(path.relative_to(data_dir))
        if path.is_dir():
            snapshot[f"{relative}/"] = "dir"
        elif path.is_file():
            snapshot[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return snapshot


def _seed_observable_boot_changes(app: Any) -> tuple[Path, Path, int, int]:
    """Leave state a normal boot would mutate (seed row, expired trash, files)."""
    import shutil
    import sqlite3
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.domain.models import DeletedItem, Profile, TaskAssignment

    settings = app.state.settings
    data_dir = settings.data_dir
    db_path = settings.db_path
    with app.state.session_factory() as session:
        if session.scalars(select(Profile)).first() is None:
            app.state.auth.users.create(email="seed-profile@study.local", password_hash=None)
    with app.state.session_factory() as session:
        task = session.scalars(select(TaskAssignment)).first()
        profile = session.scalars(select(Profile)).first()
        assert task is not None and profile is not None
        session.delete(task)
        session.add(
            DeletedItem(
                profile_id=profile.id,
                entity_type="note",
                title="expired-before-refusal",
                payload={},
                deleted_at=datetime.now(UTC) - timedelta(days=30),
                purge_after=datetime.now(UTC) - timedelta(days=1),
            )
        )
        session.commit()
    marker = data_dir / "skill-template-scan.json"
    assert marker.exists()
    marker.unlink()
    cache_dir = data_dir / "cache"
    shutil.rmtree(cache_dir, ignore_errors=True)
    app.state.engine.dispose()
    with sqlite3.connect(db_path) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for sidecar in ("-wal", "-shm"):
        Path(f"{db_path}{sidecar}").unlink(missing_ok=True)
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        tasks = int(connection.execute("SELECT COUNT(*) FROM task_assignments").fetchone()[0])
        trash = int(connection.execute("SELECT COUNT(*) FROM deleted_items").fetchone()[0])
        _revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    return marker, cache_dir, tasks, trash


def test_browser_entrypoint_refuses_existing_open_desktop_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3

    from app.auth.stores import StudyInstanceStore
    from app.local import BrowserEntrypointError

    existing = _desktop_app(
        tmp_path,
        monkeypatch,
        name="browser-open-profile",
        auth_mode="open",
    )
    factory = existing.state.session_factory
    assert StudyInstanceStore(factory).get("auth_mode") == "open"
    marker, cache_dir, tasks_before, trash_before = _seed_observable_boot_changes(existing)
    data_dir = existing.state.settings.data_dir
    db_path = existing.state.settings.db_path
    files_before = _data_snapshot(data_dir)

    monkeypatch.setenv("SA_AUTH_MODE", "authenticated")
    monkeypatch.setenv("SA_BROWSER_ENTRYPOINT", "1")
    with pytest.raises(BrowserEntrypointError) as error:
        create_app(
            _settings(
                tmp_path,
                "browser-open-profile",
                identity_mode=IdentityMode.DESKTOP,
                shell_secret="test-shell-secret",
            )
        )
    message = str(error.value)
    assert "'open' desktop profile" in message
    assert "pnpm app" in message
    assert "reset" in message
    assert "before migrations, startup seeds, boot maintenance" in message
    assert _data_snapshot(data_dir) == files_before
    assert not marker.exists()
    assert not cache_dir.exists()
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        assert (
            int(connection.execute("SELECT COUNT(*) FROM task_assignments").fetchone()[0])
            == tasks_before
        )
        assert (
            int(connection.execute("SELECT COUNT(*) FROM deleted_items").fetchone()[0])
            == trash_before
        )


def test_browser_entrypoint_preflight_refuses_before_migrations_and_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import local as local_module
    from app.storage import datastore_guard
    from studyassistant import __main__ as main_module

    existing = _desktop_app(
        tmp_path,
        monkeypatch,
        name="browser-preflight",
        auth_mode="open",
    )
    marker, cache_dir, tasks_before, trash_before = _seed_observable_boot_changes(existing)
    data_dir = existing.state.settings.data_dir
    config_dir = existing.state.settings.config_dir
    db_path = existing.state.settings.db_path
    files_before = _data_snapshot(data_dir)

    called: list[str] = []

    def fail(name: str) -> Any:
        def _raise(*args: Any, **kwargs: Any) -> Any:
            called.append(name)
            raise AssertionError(f"{name} must not run before browser preflight")

        return _raise

    monkeypatch.setattr(local_module, "bootstrap_environment", fail("bootstrap_environment"))
    monkeypatch.setattr(local_module, "run_migrations", fail("run_migrations"))
    monkeypatch.setattr(datastore_guard, "guard_datastore", fail("guard_datastore"))
    monkeypatch.setenv("SA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("SA_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("SA_IDENTITY_MODE", "desktop")
    monkeypatch.setenv("SA_AUTH_MODE", "authenticated")
    monkeypatch.setenv("SA_BROWSER_ENTRYPOINT", "1")
    monkeypatch.delenv("SA_DATABASE_URL", raising=False)

    with pytest.raises(SystemExit, match="open' desktop profile"):
        main_module.main(["studyassistant", "web"])
    assert called == []
    assert _data_snapshot(data_dir) == files_before
    assert not marker.exists()
    assert not cache_dir.exists()
    import sqlite3

    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as connection:
        assert (
            int(connection.execute("SELECT COUNT(*) FROM task_assignments").fetchone()[0])
            == tasks_before
        )
        assert (
            int(connection.execute("SELECT COUNT(*) FROM deleted_items").fetchone()[0])
            == trash_before
        )


def test_browser_entrypoint_refuses_fresh_explicit_open_without_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import local as local_module
    from app.storage import datastore_guard
    from studyassistant import __main__ as main_module

    data_dir = tmp_path / "fresh-open-data"
    config_dir = tmp_path / "fresh-open-config"
    called: list[str] = []

    def fail(name: str) -> Any:
        def _raise(*args: Any, **kwargs: Any) -> Any:
            called.append(name)
            raise AssertionError(f"{name} must not run before browser preflight")

        return _raise

    monkeypatch.setattr(local_module, "bootstrap_environment", fail("bootstrap_environment"))
    monkeypatch.setattr(local_module, "run_migrations", fail("run_migrations"))
    monkeypatch.setattr(datastore_guard, "guard_datastore", fail("guard_datastore"))
    monkeypatch.setenv("SA_DATA_DIR", str(data_dir))
    monkeypatch.setenv("SA_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("SA_IDENTITY_MODE", "desktop")
    monkeypatch.setenv("SA_AUTH_MODE", "open")
    monkeypatch.setenv("SA_BROWSER_ENTRYPOINT", "1")
    monkeypatch.delenv("SA_DATABASE_URL", raising=False)

    with pytest.raises(SystemExit, match="fresh 'open' desktop profile"):
        main_module.main(["studyassistant", "web"])
    assert called == []
    assert not data_dir.exists()
    assert not config_dir.exists()


def test_demo_login_arms_shell_and_marker_in_desktop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _desktop_app(
        tmp_path,
        monkeypatch,
        name="demo-desktop",
        auth_mode="open",
        demo_mode=True,
    )
    with AnonymousTestClient(app) as _runner:
        client = _loopback(app)
        response = client.post("/api/v1/auth/demo", headers={"Origin": LOOPBACK})
        assert response.status_code == 200, response.text
        assert client.cookies.get("sa_shell")
        assert client.cookies.get("sa_desktop_csp")
        assert client.get("/api/v1/auth/me").status_code == 200


def test_system_browser_open_navigation_arms_only_shell_cookies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_app = _desktop_app(tmp_path, monkeypatch, name="browser-open")
    nav_headers = {
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Dest": "document",
    }
    with AnonymousTestClient(open_app) as _runner:
        browser = _loopback(open_app, origin=None, headers=nav_headers)
        landing = browser.get("/")
        assert landing.status_code == 200
        assert _set_cookie_lines(landing, "sa_shell")
        assert _set_cookie_lines(landing, "sa_desktop_csp")
        assert browser.cookies.get("sa_shell")
        assert browser.cookies.get("sa_desktop_csp")
        assert browser.cookies.get("sa_access") is None
        assert browser.cookies.get("sa_refresh") is None
        # Navigation arming is not a session: without a bridge code the
        # browser cannot mint a session and still lands on login/401.
        assert browser.get("/api/v1/auth/me").status_code == 401
        assert (
            browser.post(
                "/api/v1/auth/desktop/exchange",
                json={},
                headers={
                    "Origin": LOOPBACK,
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "cors",
                },
            ).status_code
            == 401
        )

        for bad_headers in (
            {**nav_headers, "Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Mode": "navigate"},
            {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none", "Origin": LOOPBACK},
        ):
            fresh = _loopback(open_app, origin=None, headers=bad_headers)
            response = fresh.get("/")
            assert not _set_cookie_lines(response, "sa_shell")
            assert not _set_cookie_lines(response, "sa_desktop_csp")

        queried = _loopback(open_app, origin=None, headers=nav_headers).get("/?" + "shell=retired")
        assert not _set_cookie_lines(queried, "sa_shell")
        rebound = _loopback(
            open_app,
            origin=None,
            host="evil.example:8200",
            headers=nav_headers,
        ).get("/")
        assert not _set_cookie_lines(rebound, "sa_shell")
        remote = _loopback(
            open_app,
            origin=None,
            peer=("203.0.113.9", 50000),
            headers=nav_headers,
        ).get("/")
        assert not _set_cookie_lines(remote, "sa_shell")
        with_session = _loopback(
            open_app,
            origin=None,
            headers={**nav_headers, "Cookie": "sa_access=stale"},
        ).get("/")
        assert not _set_cookie_lines(with_session, "sa_shell")

    authenticated = _desktop_app(
        tmp_path,
        monkeypatch,
        name="browser-auth",
        auth_mode="authenticated",
    )
    with AnonymousTestClient(authenticated) as _runner:
        denied = _loopback(
            authenticated,
            origin=None,
            headers=nav_headers,
        ).get("/")
        assert not _set_cookie_lines(denied, "sa_shell")

    server = _server_app(tmp_path, name="browser-server")
    with AnonymousTestClient(server) as _runner:
        denied = _loopback(server, origin=None, headers=nav_headers).get("/")
        assert not _set_cookie_lines(denied, "sa_shell")


def test_refresh_origin_carve_out_matrix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _server_app(
        tmp_path,
        name="refresh-public",
        public_url="https://example.com/",
        cookie_secure=False,
        setup_token="test-setup-token",
        setup_token_expires_at=datetime.now(UTC) + timedelta(days=1),
        registration_closed_after_setup=False,
    )
    with AnonymousTestClient(app) as _runner:
        kit = app.state.auth
        assert kit.config.public_origin == "https://example.com"
        assert kit.config.auth_exempt_prefixes == ()
        raw = AnonymousTestClient(app, headers={"X-Setup-Token": "test-setup-token"})
        registered = raw.post(
            "/api/v1/auth/register",
            json={"email": "refresh@study.local", "password": PASSWORD},
        )
        assert registered.status_code == 201, registered.text
        cross = raw.post("/api/v1/auth/refresh", headers={"Origin": "https://evil.example"})
        assert cross.status_code == 403
        null_origin = raw.post("/api/v1/auth/refresh", headers={"Origin": "null"})
        assert null_origin.status_code == 403
        scheme_mismatch = raw.post("/api/v1/auth/refresh", headers={"Origin": "http://example.com"})
        assert scheme_mismatch.status_code == 403

        access_only = AnonymousTestClient(
            app,
            headers={"Cookie": f"sa_access={raw.cookies.get('sa_access')}"},
        )
        access_only_response = access_only.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://example.com"},
        )
        assert access_only_response.status_code == 401
        assert not _set_cookie_lines(access_only_response, "sa_refresh")

        refreshed = raw.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://example.com"},
        )
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.headers["cache-control"] == "no-store"
        no_json_body = raw.post(
            "/api/v1/auth/refresh",
            headers={
                "Origin": "https://example.com:443",
                "Content-Type": "text/plain",
            },
            content="not-json",
        )
        assert no_json_body.status_code == 200, no_json_body.text
        refresh_token = raw.cookies.get("sa_refresh")
        assert refresh_token
        bearer = AnonymousTestClient(app, headers={"Authorization": f"Bearer {refresh_token}"})
        bearer_response = bearer.post("/api/v1/auth/refresh")
        assert bearer_response.status_code == 200, bearer_response.text

    app_url_app = _server_app(
        tmp_path,
        name="refresh-app-url",
        app_url="https://app.example.com",
        cookie_secure=False,
        setup_token="test-setup-token",
        setup_token_expires_at=datetime.now(UTC) + timedelta(days=1),
        registration_closed_after_setup=False,
    )
    with AnonymousTestClient(app_url_app) as _runner:
        assert app_url_app.state.auth.config.public_origin == "https://app.example.com"
        raw = AnonymousTestClient(
            app_url_app,
            headers={"X-Setup-Token": "test-setup-token"},
        )
        assert (
            raw.post(
                "/api/v1/auth/register",
                json={"email": "app-url@study.local", "password": PASSWORD},
            ).status_code
            == 201
        )
        accepted = raw.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://app.example.com"},
        )
        assert accepted.status_code == 200, accepted.text

    desktop_app = _desktop_app(
        tmp_path,
        monkeypatch,
        name="refresh-desktop",
        auth_mode="authenticated",
    )
    with AnonymousTestClient(desktop_app) as _runner:
        client = _loopback(desktop_app)
        registered = _register_desktop(client)
        assert registered.status_code == 201, registered.text
        refreshed = client.post(
            "/api/v1/auth/refresh",
            headers={"Origin": LOOPBACK},
        )
        assert refreshed.status_code == 200, refreshed.text
        assert client.cookies.get("sa_shell")
        assert client.cookies.get("sa_desktop_csp")
        assert (
            client.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "https://127.0.0.1:8200"},
            ).status_code
            == 403
        )
