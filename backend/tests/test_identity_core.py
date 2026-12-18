from pathlib import Path

import pytest
from conftest import AnonymousTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nx_auth import AuthConfig
from nx_auth.testing import csrf_headers, make_test_keyring
from nx_auth.tokens import AuthMode, TokenKind, mint_token
from sqlalchemy import select

from app.auth.stores import StudyInstanceStore, StudyUserStore
from app.core.config import Settings
from app.domain.models import AuditEvent as AuditEventRow
from app.main import create_app


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        **overrides,  # type: ignore[arg-type]
    )


@pytest.mark.contract  # §18.2 — login + refresh path recovers over the real adapters
def test_register_login_refresh_me_over_study_adapters(raw_client: TestClient) -> None:
    created = raw_client.post(
        "/api/v1/auth/register",
        json={"email": "First@Example.com", "password": "correct-horse-battery"},
    )
    assert created.status_code == 201
    assert created.json()["is_admin"] is True
    assert created.json()["email"] == "first@example.com"
    me = raw_client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["id"] == created.json()["id"]
    # TestClient.app is untyped on the anonymous alias; the app carries
    # the kit config whose cookie prefix names the CSRF echo cookie.
    kit_cfg = raw_client.app.state.auth.config  # type: ignore[attr-defined]
    rotated = raw_client.post(
        "/api/v1/auth/refresh",
        headers={**csrf_headers(raw_client, kit_cfg), "Origin": "http://testserver"},
    )
    assert rotated.status_code == 200
    out = raw_client.post("/api/v1/auth/logout", headers=csrf_headers(raw_client, kit_cfg))
    assert out.status_code == 200
    assert raw_client.get("/api/v1/auth/me").status_code == 401


@pytest.mark.contract  # §18.6 — server entrypoint is authenticated, DB-authoritative
def test_server_instance_boots_authenticated(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    assert StudyInstanceStore(factory).get("auth_mode") == "authenticated"


@pytest.mark.contract  # §18.6 — open desktop exchange exists only here, mints local-boot
def test_desktop_instance_boots_open_and_exchange_provisions_owner(
    desktop_client: TestClient,
) -> None:
    app = desktop_client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    assert StudyInstanceStore(factory).get("auth_mode") == "open"
    loopback = AnonymousTestClient(
        app,
        base_url="http://127.0.0.1:8200",
        headers={"Host": "127.0.0.1:8200", "Origin": "http://127.0.0.1:8200"},
        client=("127.0.0.1", 50000),
    )
    code = app.state.auth.issue_shell_code()
    exchanged = loopback.post("/api/v1/auth/desktop/exchange", json={"code": code})
    assert exchanged.status_code == 200, exchanged.text
    body = exchanged.json()
    assert body["is_admin"] is True
    user = StudyUserStore(factory).get(body["id"])
    assert user is not None
    assert user.password_hash is None
    assert loopback.get("/api/v1/auth/me").status_code == 200


@pytest.mark.contract  # §18.6 — the exchange/Dim surface is shell-secret gated
def test_desktop_api_requires_shell_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # SA_SHELL=1 = the shell.py attachment flag (§11 gate arms only for
    # shell-attached processes; ADR-0023).
    monkeypatch.setenv("SA_SHELL", "1")
    app = create_app(
        _settings(
            tmp_path,
            identity_mode="desktop",
            shell_secret="test-shell-secret",
        )
    )
    kit = app.state.auth
    assert kit.config.identity_mode == "desktop", "SA_IDENTITY_MODE rides the §16 map"
    assert kit.config.require_shell_secret is True, (
        "the computed §11 value must reach the kit config (S11)"
    )
    with TestClient(app) as unauthenticated:
        # Public health and exact pre-login instance config skip the shell
        # gate (no owner data); ordinary session routes stay gated.
        assert unauthenticated.get("/api/v1/health").status_code == 200
        assert unauthenticated.get("/api/v1/instance/config").status_code == 200
        assert unauthenticated.get("/api/v1/profiles").status_code == 403
        shell = kit.shell_bootstrap.shell_token_value
        with_shell = AnonymousTestClient(app, headers={"Cookie": f"sa_shell={shell}"})
        assert with_shell.get("/api/v1/profiles").status_code == 401


@pytest.mark.contract  # ADR-0023 — shell-less desktop dev leaves the gate open
def test_shell_less_desktop_dev_does_not_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Desktop identity WITHOUT an attached shell (`run-dev.sh`: uvicorn +
    vite — no SA_SHELL=1, no `?shell=` carrier) must not arm the §11 gate,
    or the dev SPA could never authenticate — and must say so loudly."""
    monkeypatch.delenv("SA_SHELL", raising=False)
    with caplog.at_level("WARNING"):
        app = create_app(_settings(tmp_path, identity_mode="desktop"))
    assert app.state.auth.config.require_shell_secret is False
    assert any(
        "X-Shell-Token gate is DISARMED" in record.getMessage() for record in caplog.records
    ), "a disarmed gate warns loudly (S11)"
    with TestClient(app) as unauthenticated:
        assert unauthenticated.get("/api/v1/health").status_code == 200
        assert unauthenticated.get("/api/v1/auth/me").status_code != 403, (
            "shell-less desktop dev must not gate the API"
        )


@pytest.mark.contract  # §18.6 — the gate arms on shell attachment only (S11)
def test_env_require_shell_secret_never_arms_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`SA_REQUIRE_SHELL_SECRET=1` must not arm a gate no shell can answer:
    `require_shell_secret` is computed (`SA_SHELL=1`), never env-set."""
    monkeypatch.delenv("SA_SHELL", raising=False)
    monkeypatch.setenv("SA_REQUIRE_SHELL_SECRET", "1")
    app = create_app(_settings(tmp_path, identity_mode="desktop"))
    assert app.state.auth.config.require_shell_secret is False
    with TestClient(app) as unauthenticated:
        assert unauthenticated.get("/api/v1/health").status_code == 200


@pytest.mark.contract  # §18.6 — DIM mounts on the desktop row only (§4.3)
def test_server_entrypoint_never_routes_dim(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as server:
        exchanged = server.post(
            "/api/v1/auth/desktop/exchange", headers={"X-Shell-Token": "anything"}
        )
    assert exchanged.status_code == 404, "the server entrypoint never routes DIM (§4.3)"


@pytest.mark.contract  # §18.6 — env flip cannot change auth_mode after init
def test_auth_mode_is_init_only(tmp_path: Path) -> None:
    # desktop + open is the legal DIM row (§4); the server row is pinned
    # by test_contract_identity_glue (S1: open coerces to authenticated).
    first = create_app(_settings(tmp_path, identity_mode="desktop", auth_mode="open"))
    with TestClient(first):
        pass
    first_factory = first.state.session_factory
    assert StudyInstanceStore(first_factory).get("auth_mode") == "open"
    second = create_app(_settings(tmp_path, identity_mode="desktop", auth_mode="authenticated"))
    second_factory = second.state.session_factory
    assert StudyInstanceStore(second_factory).get("auth_mode") == "open"


@pytest.mark.contract  # §18.6 — local-boot token on an authenticated instance ⇒ 401
def test_local_boot_token_rejected_on_authenticated_instance(
    raw_client: TestClient,
) -> None:
    from nx_auth.cookies import cookie_names

    app = raw_client.app
    assert isinstance(app, FastAPI)
    kit = app.state.auth
    token = mint_token(
        make_test_keyring(),
        AuthConfig(iss="study"),
        kind=TokenKind.SESSION,
        sub="someone",
        ver=1,
        auth_mode=AuthMode.LOCAL_BOOT,
    )
    response = raw_client.get(
        "/api/v1/auth/me", headers={"Cookie": f"{cookie_names(kit.config).access}={token}"}
    )
    assert response.status_code == 401


def test_audit_trail_written(raw_client: TestClient) -> None:
    created = raw_client.post(
        "/api/v1/auth/register",
        json={"email": "audited@example.com", "password": "correct-horse-battery"},
    )
    assert created.status_code == 201
    app = raw_client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        actions = {row.action for row in session.scalars(select(AuditEventRow)).all()}
    assert "auth.register" in actions


def test_domain_api_requires_session(raw_client: TestClient) -> None:
    from starlette.websockets import WebSocketDisconnect

    assert raw_client.get("/api/v1/fs/dirs").status_code == 401
    assert raw_client.get("/api/v1/health").status_code == 200
    with pytest.raises(WebSocketDisconnect), raw_client.websocket_connect("/ws"):
        pass
