"""Study's auth-kit password step-up adoption (plan 89).

The kit owns the closed action vocabulary and the enforcement point; study
owns the proof store (`step_up_proofs`) and mounts the kit's
`POST /api/v1/auth/step-up`. A proof is a fresh password re-authentication
bound to one session family and one action, so it can never authorize another
family or another action.
"""

from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from alembic.config import Config
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from migration_head import HEAD_REVISION
from nx_auth.stepup import StepUpAction
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.auth.stores import StudyStepUpStore
from app.domain.models import AuditEvent as AuditEventRow

REPO_ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "stepup-password-1"
ADMIN_EMAIL = "stepup-admin@study.local"
TARGET_EMAIL = "stepup-target@study.local"


def _csrf(raw_client: TestClient) -> dict[str, str]:
    token = raw_client.cookies.get("sa_csrf")
    assert token
    return {"X-CSRF-Token": token}


def _register(raw_client: TestClient, email: str, password: str = PASSWORD) -> str:
    created = raw_client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _admin_and_target(raw_client: TestClient) -> tuple[TestClient, TestClient, str]:
    _register(raw_client, ADMIN_EMAIL)
    target = AnonymousTestClient(raw_client.app)
    target_id = _register(target, TARGET_EMAIL)
    return raw_client, target, target_id


def _proof(raw_client: TestClient, action: str, password: str = PASSWORD) -> Any:
    return raw_client.post(
        "/api/v1/auth/step-up",
        json={"action": action, "password": password},
        headers=_csrf(raw_client),
    )


def _patch(raw_client: TestClient, target_id: str, payload: dict[str, object]) -> Any:
    return raw_client.patch(
        f"/api/v1/admin/users/{target_id}", json=payload, headers=_csrf(raw_client)
    )


def _family_id(raw_client: TestClient) -> str:
    token = raw_client.cookies.get("sa_access")
    assert token
    claims = jwt.decode(token, options={"verify_signature": False})
    return str(claims["fid"])


def test_role_change_requires_a_fresh_password_proof(raw_client: TestClient) -> None:
    admin, _target, target_id = _admin_and_target(raw_client)

    denied = _patch(admin, target_id, {"is_admin": False})
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {
        "code": "step_up_required",
        "action": "role_change",
    }

    issued = _proof(admin, "role_change")
    assert issued.status_code == 200, issued.text
    assert issued.json()["action"] == "role_change"

    allowed = _patch(admin, target_id, {"is_admin": False})
    assert allowed.status_code == 200, allowed.text


def test_grant_admin_and_deactivation_use_their_own_actions(raw_client: TestClient) -> None:
    admin, _target, target_id = _admin_and_target(raw_client)

    denied = _patch(admin, target_id, {"is_admin": True})
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {
        "code": "step_up_required",
        "action": "grant_admin",
    }
    assert _proof(admin, "grant_admin").status_code == 200
    assert _patch(admin, target_id, {"is_admin": True}).status_code == 200

    deactivate_denied = _patch(admin, target_id, {"is_active": False})
    assert deactivate_denied.status_code == 403, deactivate_denied.text
    assert deactivate_denied.json()["detail"] == {
        "code": "step_up_required",
        "action": "force_logout",
    }
    assert _proof(admin, "force_logout").status_code == 200
    assert _patch(admin, target_id, {"is_active": False}).status_code == 200


def test_reset_and_force_logout_each_need_their_own_action_proof(
    raw_client: TestClient,
) -> None:
    admin, _target, target_id = _admin_and_target(raw_client)

    reset_denied = admin.post(
        f"/api/v1/admin/users/{target_id}/reset-password",
        json={"new_password": "stepup-password-2"},
        headers=_csrf(admin),
    )
    assert reset_denied.status_code == 403, reset_denied.text
    assert reset_denied.json()["detail"]["action"] == "reset_credential"

    force_denied = admin.post(
        f"/api/v1/admin/users/{target_id}/force-logout",
        headers=_csrf(admin),
    )
    assert force_denied.status_code == 403, force_denied.text
    assert force_denied.json()["detail"]["action"] == "force_logout"

    assert _proof(admin, "reset_credential").status_code == 200
    reset = admin.post(
        f"/api/v1/admin/users/{target_id}/reset-password",
        json={"new_password": "stepup-password-2"},
        headers=_csrf(admin),
    )
    assert reset.status_code == 204, reset.text

    assert _proof(admin, "force_logout").status_code == 200
    forced = admin.post(
        f"/api/v1/admin/users/{target_id}/force-logout",
        headers=_csrf(admin),
    )
    assert forced.status_code == 204, forced.text


def test_a_proof_for_one_action_never_authorizes_another(raw_client: TestClient) -> None:
    admin, _target, target_id = _admin_and_target(raw_client)

    assert _proof(admin, "role_change").status_code == 200
    denied = admin.post(
        f"/api/v1/admin/users/{target_id}/reset-password",
        json={"new_password": "stepup-password-2"},
        headers=_csrf(admin),
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {
        "code": "step_up_required",
        "action": "reset_credential",
    }


def test_wrong_password_is_401_and_audited_as_denied(
    raw_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    admin, _target, _target_id = _admin_and_target(raw_client)

    caplog.set_level(logging.DEBUG)
    failed = _proof(admin, "role_change", password="not-the-password")
    assert failed.status_code == 401, failed.text
    assert failed.json()["detail"] == {"code": "step_up_failed"}
    assert PASSWORD not in caplog.text
    assert "not-the-password" not in caplog.text

    app = raw_client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        rows = session.scalars(
            select(AuditEventRow.outcome).where(
                AuditEventRow.action == "auth.step_up",
                AuditEventRow.resource == "role_change",
            )
        ).all()
    assert "denied" in rows


def test_a_missing_session_family_fails_closed(raw_client: TestClient) -> None:
    app = raw_client.app
    assert isinstance(app, FastAPI)
    # A real session token without a family (`fid`) is the familyless
    # local-boot shape: a family-bound proof is impossible.
    cookie, csrf, _profile = mint_session(app, family=False)
    familyless = AnonymousTestClient(app, headers={"Cookie": cookie, "X-CSRF-Token": csrf})
    response = familyless.post(
        "/api/v1/auth/step-up",
        json={"action": "role_change", "password": "fixture-password-study"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == {"code": "step_up_unavailable"}


def test_an_expired_proof_is_refused(raw_client: TestClient) -> None:
    admin, _target, target_id = _admin_and_target(raw_client)
    app = raw_client.app
    assert isinstance(app, FastAPI)
    family = _family_id(admin)
    store = app.state.auth.step_up_store
    assert store is not None
    issued_at = datetime.now(UTC) - timedelta(minutes=20)
    store.register(
        family_id=family,
        action=StepUpAction.ROLE_CHANGE,
        methods=("password",),
        issued_at=issued_at,
        expires_at=issued_at + timedelta(minutes=1),
    )
    assert (
        store.valid(
            family_id=family,
            action=StepUpAction.ROLE_CHANGE,
            now=datetime.now(UTC),
        )
        is False
    )

    denied = _patch(admin, target_id, {"is_admin": False})
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {
        "code": "step_up_required",
        "action": "role_change",
    }


def test_a_proof_is_bound_to_the_session_family(raw_client: TestClient) -> None:
    admin, _target, target_id = _admin_and_target(raw_client)
    app = raw_client.app
    assert isinstance(app, FastAPI)
    other = AnonymousTestClient(app)
    login = other.post("/api/v1/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD})
    assert login.status_code == 200, login.text
    assert _family_id(other) != _family_id(admin)

    assert _proof(admin, "role_change").status_code == 200
    denied = _patch(other, target_id, {"is_admin": False})
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["action"] == "role_change"

    assert _proof(other, "role_change").status_code == 200
    allowed = _patch(other, target_id, {"is_admin": False})
    assert allowed.status_code == 200, allowed.text


def test_a_proof_can_be_replayed_within_its_ttl(raw_client: TestClient) -> None:
    admin, _first, first_id = _admin_and_target(raw_client)
    second = AnonymousTestClient(raw_client.app)
    second_id = _register(second, "stepup-target-2@study.local")

    assert _proof(admin, "role_change").status_code == 200
    assert _patch(admin, first_id, {"is_active": True}).status_code == 200
    assert _patch(admin, second_id, {"is_active": True}).status_code == 200


def test_step_up_store_roundtrip(raw_client: TestClient) -> None:
    app = raw_client.app
    assert isinstance(app, FastAPI)
    kit = app.state.auth
    user = kit.users.create(
        email="stepup-store@study.local",
        password_hash=None,
        is_admin=False,
    )
    family = kit.sessions.create(
        user_id=user.id,
        refresh_jti_hash="a" * 64,
        expires_at=datetime.now(UTC) + timedelta(days=1),
        absolute_expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    now = datetime.now(UTC)
    kit.step_up_store.register(
        family_id=family,
        action=StepUpAction.DELETE,
        methods=("password",),
        issued_at=now,
        expires_at=now + timedelta(minutes=10),
    )
    assert kit.step_up_store.valid(family_id=family, action=StepUpAction.DELETE, now=now)
    assert not kit.step_up_store.valid(family_id=family, action=StepUpAction.EXPORT, now=now)
    # Replace, not duplicate: the unique (family, action) row now expires.
    kit.step_up_store.register(
        family_id=family,
        action=StepUpAction.DELETE,
        methods=("password",),
        issued_at=now,
        expires_at=now - timedelta(seconds=1),
    )
    assert not kit.step_up_store.valid(family_id=family, action=StepUpAction.DELETE, now=now)


def test_step_up_store_roundtrips_on_sqlite(tmp_path: Path) -> None:
    from app.domain.models import AuthSession, User
    from app.storage.db import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'store.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(UTC)
    with factory() as session:
        user = User(id=str(uuid.uuid4()), email="sqlite-store@study.local")
        session.add(user)
        session.flush()
        family = AuthSession(
            id=str(uuid.uuid4()),
            user_id=user.id,
            refresh_jti_hash="b" * 64,
            expires_at=now + timedelta(days=1),
            absolute_expires_at=now + timedelta(days=7),
        )
        session.add(family)
        session.commit()
        family_id = str(family.id)

    store = StudyStepUpStore(factory)
    store.register(
        family_id=family_id,
        action=StepUpAction.ROLE_CHANGE,
        methods=("password",),
        issued_at=now,
        expires_at=now + timedelta(minutes=10),
    )
    assert store.valid(family_id=family_id, action=StepUpAction.ROLE_CHANGE, now=now)
    store.register(
        family_id=family_id,
        action=StepUpAction.ROLE_CHANGE,
        methods=("password",),
        issued_at=now,
        expires_at=now - timedelta(seconds=1),
    )
    assert not store.valid(family_id=family_id, action=StepUpAction.ROLE_CHANGE, now=now)
    engine.dispose()


def _cfg(db_path: Path) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return config


def test_migration_round_trip_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "step-up.db"
    config = _cfg(db_path)
    command.upgrade(config, "head")

    with sqlite3.connect(db_path) as raw:
        tables = {
            row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "step_up_proofs" in tables
        columns = {
            row[1]: (row[2], bool(row[3]), bool(row[5]))
            for row in raw.execute("PRAGMA table_info(step_up_proofs)").fetchall()
        }
        assert columns["family_id"][1:] == (True, False)
        assert columns["action"][0].startswith("VARCHAR")
        assert columns["methods"][1:] == (True, False)
        assert columns["issued_at"][1:] == (True, False)
        assert columns["expires_at"][1:] == (True, False)
        fk = {
            (row[2], row[3], row[6])
            for row in raw.execute("PRAGMA foreign_key_list(step_up_proofs)").fetchall()
        }
        assert ("auth_sessions", "family_id", "CASCADE") in fk
        indexes = raw.execute("PRAGMA index_list(step_up_proofs)").fetchall()
        index_names = {row[1] for row in indexes}
        assert "ix_step_up_proofs_expires_at" in index_names
        assert "ix_step_up_proofs_family_id" in index_names
        unique_indexes = {row[1] for row in indexes if row[2]}
        assert unique_indexes
        unique_columns = {
            tuple(row[2] for row in raw.execute(f"PRAGMA index_info({name})").fetchall())
            for name in unique_indexes
        }
        assert ("family_id", "action") in unique_columns

    command.downgrade(config, "0042_persona_builtins")
    with sqlite3.connect(db_path) as raw:
        tables = {
            row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "step_up_proofs" not in tables

    command.upgrade(config, "head")
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            HEAD_REVISION
        )
