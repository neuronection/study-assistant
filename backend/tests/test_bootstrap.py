"""First-admin bootstrap window (plan 88a §4.3).

The anonymous registration window closes after the first user. An optional
one-time setup token is bound to zero users, expiring and audited; an
explicit `registration_enabled=False` keeps the kit's refusal.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from conftest import AnonymousTestClient
from fastapi import FastAPI
from sqlalchemy import select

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
    client,
    email: str,
    password: str = "a-long-enough-password",
    token: str | None = None,
):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password},
        headers={"X-Setup-Token": token} if token else None,
    )


def test_first_anonymous_admin_works_then_registration_closes(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    with AnonymousTestClient(app) as client:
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


def test_operator_can_opt_back_into_open_self_signup(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, registration_closed_after_setup=False))
    with AnonymousTestClient(app) as client:
        first = register(client, "optin-first@study.local")
        assert first.status_code == 201, first.text
        assert first.json()["is_admin"] is True
        second = register(client, "optin-second@study.local")
        assert second.status_code == 201, second.text
        assert second.json()["is_admin"] is False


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
    with AnonymousTestClient(app) as client:
        assert register(client, "audit-first@study.local").status_code == 201
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        rows = session.scalars(select(AuditEvent).where(AuditEvent.action == "auth.register")).all()
    assert rows
    assert all("password" not in (row.resource or "").lower() for row in rows)
