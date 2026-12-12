"""First-admin bootstrap window (plan 88a §4.3; security fixes B1/M1/M3).

On a server, a tokenless remote first registration is refused. The first
claim needs an expiring one-time setup token or a loopback caller. The
window closes after the first user, the bootstrap claim is atomic across
processes, and an explicit `registration_enabled=False` keeps the kit's
refusal.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any

from conftest import AnonymousTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.auth.stores import StudyUserStore
from app.core.config import Settings
from app.domain.models import AuditEvent, User
from app.main import create_app


def settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        **overrides,  # type: ignore[arg-type]
    )


def register(
    client: TestClient,
    email: str,
    password: str = "a-long-enough-password",
    token: str | None = None,
) -> Any:
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
        headers={"X-Setup-Token": token} if token else None,
    )


def test_tokenless_remote_first_registration_is_refused(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    with AnonymousTestClient(app) as client:
        refused = register(client, "first@study.local")
        assert refused.status_code == 403, refused.text
        with app.state.session_factory() as session:
            assert session.scalars(select(User)).all() == []


def test_proxied_loopback_does_not_enable_tokenless_setup(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    with AnonymousTestClient(
        app,
        client=("127.0.0.1", 50000),
        headers={"X-Forwarded-For": "203.0.113.9"},
    ) as client:
        refused = register(client, "proxied@study.local")
        assert refused.status_code == 403, refused.text
        with app.state.session_factory() as session:
            assert session.scalars(select(User)).all() == []


def test_loopback_tokenless_setup_works_then_registration_closes(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    with AnonymousTestClient(app, client=("127.0.0.1", 50000)) as client:
        first = register(client, "first@study.local")
        assert first.status_code == 201, first.text
        assert first.json()["is_admin"] is True

        second = register(client, "second@study.local")
        assert second.status_code == 403, second.text
        with app.state.session_factory() as session:
            assert (
                session.scalars(select(User).where(User.email == "second@study.local")).first()
                is None
            )

        # The first admin reaches the admin surface; the closed second user
        # never existed to call it.
        assert client.get("/api/v1/admin/users").status_code == 200


def test_explicit_registration_disabled_refuses_even_the_first_user(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, registration_enabled=False))
    with AnonymousTestClient(app) as client:
        refused = register(client, "nope@study.local")
        assert refused.status_code == 403, refused.text
        with app.state.session_factory() as session:
            assert session.scalars(select(User)).all() == []


def test_setup_token_required_and_audited(tmp_path: Path) -> None:
    token = "one-time-setup-token"
    app = create_app(
        settings(
            tmp_path,
            setup_token=token,
            setup_token_expires_at=datetime.now(UTC) + timedelta(minutes=15),
            registration_closed_after_setup=True,
        )
    )
    with AnonymousTestClient(app) as client:
        missing = register(client, "token-missing@study.local")
        assert missing.status_code == 403, missing.text
        wrong = register(client, "token-wrong@study.local", token="nope")
        assert wrong.status_code == 403, wrong.text
        accepted = register(client, "token-first@study.local", token=token)
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["is_admin"] is True

        # The token is bound to zero users: a used token cannot mint a
        # second account or a second admin.
        used = register(client, "token-second@study.local", token=token)
        assert used.status_code == 403, used.text

        with app.state.session_factory() as session:
            actions = [row.action for row in session.scalars(select(AuditEvent))]
        assert "auth.setup_claim" in actions
        assert actions.count("auth.setup_claim") >= 2  # success + used denial
        assert actions.count("auth.register") >= 1


def test_expired_setup_token_fails_closed(tmp_path: Path) -> None:
    app = create_app(
        settings(
            tmp_path,
            setup_token="expired-token",
            setup_token_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    )
    with AnonymousTestClient(app) as client:
        refused = register(client, "expired@study.local", token="expired-token")
        assert refused.status_code == 403, refused.text
        with app.state.session_factory() as session:
            assert session.scalars(select(User)).all() == []


def test_setup_token_without_expiry_fails_closed(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, setup_token="no-expiry-token"))
    with AnonymousTestClient(app) as client:
        refused = register(client, "no-expiry@study.local", token="no-expiry-token")
        assert refused.status_code == 403, refused.text
        with app.state.session_factory() as session:
            assert session.scalars(select(User)).all() == []
            actions = [row.action for row in session.scalars(select(AuditEvent))]
        assert "auth.setup_claim" in actions


def test_operator_can_opt_back_into_open_self_signup(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, registration_closed_after_setup=False))
    with AnonymousTestClient(app, client=("127.0.0.1", 50000)) as client:
        first = register(client, "optin-first@study.local")
        assert first.status_code == 201, first.text
        assert first.json()["is_admin"] is True
        second = register(client, "optin-second@study.local")
        assert second.status_code == 201, second.text
        assert second.json()["is_admin"] is False


def test_concurrent_first_registration_claims_one_admin(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    assert isinstance(app, FastAPI)
    barrier = Barrier(2)

    def create(email: str) -> bool:
        store = StudyUserStore(app.state.session_factory)
        barrier.wait()
        user = store.create(email=email, password_hash=None, is_admin=None)
        return user.is_admin

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, ["race-a@study.local", "race-b@study.local"]))

    assert results.count(True) == 1
    assert results.count(False) == 1
    with app.state.session_factory() as session:
        admins = int(
            session.scalar(select(func.count()).select_from(User).where(User.is_admin.is_(True)))
            or 0
        )
    assert admins == 1


def test_instance_config_exposes_typed_registration_state(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    with AnonymousTestClient(app) as client:
        body = client.get("/api/v1/instance/config").json()
    assert body["registration_enabled"] is True
    assert body["registration_open"] is False
    assert body["registration_closed"] == "setup_token_required"

    disabled = create_app(settings(tmp_path / "disabled", registration_enabled=False))
    with AnonymousTestClient(disabled) as client:
        body = client.get("/api/v1/instance/config").json()
    assert body["registration_open"] is False
    assert body["registration_closed"] == "disabled"


def test_desktop_registration_keeps_kit_owned_mode_semantics(tmp_path: Path) -> None:
    # Desktop open instances answer 404 (no self-signup); the server
    # bootstrap window middleware must not turn that into 403.
    app = create_app(settings(tmp_path, identity_mode="desktop"))
    with AnonymousTestClient(app) as client:
        refused = register(client, "desktop@study.local")
        assert refused.status_code == 404, refused.text


def test_first_admin_audit_actor_is_not_a_secret(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    assert isinstance(app, FastAPI)
    with AnonymousTestClient(app, client=("127.0.0.1", 50000)) as client:
        assert register(client, "audit-first@study.local").status_code == 201
    with app.state.session_factory() as session:
        rows = session.scalars(select(AuditEvent).where(AuditEvent.action == "auth.register")).all()
    assert rows
    assert all("password" not in (row.resource or "").lower() for row in rows)
