"""Auth-kit cookie shell bootstrap and refresh-origin route rules (plan 258)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import AnonymousTestClient
from fastapi.testclient import TestClient
from nx_auth.instance import IdentityMode

from app.core.config import Settings
from app.main import create_app


def _loopback(app: Any, **headers: str) -> TestClient:
    return AnonymousTestClient(
        app,
        base_url="http://127.0.0.1:8200",
        headers={
            "Host": "127.0.0.1:8200",
            "Origin": "http://127.0.0.1:8200",
            **headers,
        },
        client=("127.0.0.1", 50000),
    )


def test_desktop_exchange_loopback_code_replay_and_server_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SA_SHELL", "1")
    desktop = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            identity_mode=IdentityMode.DESKTOP,
            shell_secret="test-shell-secret",
            log_level="WARNING",
            app_env="test",
        )
    )
    with TestClient(desktop) as _client:
        loopback = _loopback(desktop)
        assert (
            loopback.post(
                "/api/v1/auth/desktop/exchange",
                json={"code": desktop.state.auth.issue_shell_code()},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        code = desktop.state.auth.issue_shell_code()
        exchanged = loopback.post("/api/v1/auth/desktop/exchange", json={"code": code})
        assert exchanged.status_code == 200, exchanged.text
        assert "sa_access" in loopback.cookies
        assert "sa_shell" in loopback.cookies
        assert "sa_desktop_csp" in loopback.cookies
        assert code not in exchanged.text
        replay = _loopback(desktop).post("/api/v1/auth/desktop/exchange", json={"code": code})
        assert replay.status_code in {401, 403}

    server = create_app(
        Settings(
            data_dir=tmp_path / "server",
            config_dir=tmp_path / "server-config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
        )
    )
    with TestClient(server) as _server_client:
        response = _loopback(server).post(
            "/api/v1/auth/desktop/exchange",
            json={"code": server.state.auth.issue_shell_code()},
        )
        assert response.status_code == 404


def test_refresh_server_configured_origin_and_cookie_only_credential(
    tmp_path: Path,
) -> None:
    settings = Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        public_url="http://example.com",
        setup_token="test-setup-token",
        setup_token_expires_at=datetime.now(UTC) + timedelta(days=1),
        registration_closed_after_setup=False,
    )
    app = create_app(settings)
    with TestClient(app) as _client:
        raw = AnonymousTestClient(app, headers={"X-Setup-Token": "test-setup-token"})
        registered = raw.post(
            "/api/v1/auth/register",
            json={"email": "refresh@study.local", "password": "correct-horse-battery"},
        )
        assert registered.status_code == 201, registered.text
        cross = raw.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "https://evil.example"},
        )
        assert cross.status_code == 403
        null_origin = raw.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "null"},
        )
        assert null_origin.status_code == 403
        # Access cookie alone is never refresh authority.
        from nx_auth.cookies import cookie_names

        access_name = cookie_names(app.state.auth.config).access
        access = raw.cookies.get(access_name)
        assert access
        access_only = AnonymousTestClient(app, headers={"Cookie": f"{access_name}={access}"})
        assert (
            access_only.post(
                "/api/v1/auth/refresh",
                headers={"Origin": "http://example.com"},
            ).status_code
            == 401
        )
        rotated = raw.post(
            "/api/v1/auth/refresh",
            headers={"Origin": "http://example.com"},
        )
        assert rotated.status_code == 200, rotated.text
        assert rotated.headers["cache-control"] == "no-store"
