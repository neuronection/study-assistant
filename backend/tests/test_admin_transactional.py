"""Transactional admin mutations through the real study adapters (plan 88b).

Exercises `StudyUserStore.apply_user_mutation` + `StudyAuditSink.record_in_session`
directly and through the mounted kit admin routes: one transaction for the
state change, `ver` bump, last-active-admin guard and audit row.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

from conftest import AnonymousTestClient, _settings, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nx_auth.audit import AuditEvent
from nx_auth.protocols import LastAdminError
from sqlalchemy import select

from app.auth.stores import StudyAuditSink, StudyUserStore
from app.domain.models import AuditEvent as AuditEventRow
from app.main import create_app


def echo(client: TestClient) -> dict[str, str]:
    jar_token = client.cookies.get("sa_csrf")
    if jar_token:
        return {"X-CSRF-Token": jar_token}
    return {"X-CSRF-Token": str(client.headers.get("X-CSRF-Token"))}


ADMIN_EMAIL = "session@study.local"
FIXTURE_PASSWORD = "fixture-password-study"


def login_admin(app: Any) -> TestClient:
    admin = AnonymousTestClient(app)
    response = admin.post(
        "/api/v1/auth/login",
        json={"email": ADMIN_EMAIL, "password": FIXTURE_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return admin


def prove(client: TestClient, action: str) -> None:
    response = client.post(
        "/api/v1/auth/step-up",
        json={"action": action, "password": FIXTURE_PASSWORD},
        headers=echo(client),
    )
    assert response.status_code == 200, response.text


class FailingAuditSink:
    def record_in_session(self, session: Any, event: AuditEvent) -> None:
        del session, event
        raise RuntimeError("audit store unavailable")


def test_mutation_and_audit_commit_together(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    store = StudyUserStore(factory)
    sink = StudyAuditSink(factory)
    target = store.create(email="tx-target@study.local", password_hash=None)

    updated = store.apply_user_mutation(
        target.id,
        is_admin=True,
        guard_last_admin=True,
        audit=sink,
        audit_event=AuditEvent(
            actor="actor-1",
            action="admin.user_update",
            resource=target.id,
            outcome="ok",
            details={"is_admin": "true"},
        ),
    )
    assert updated is not None
    assert updated.is_admin is True
    assert updated.token_version == target.token_version + 1

    with factory() as session:
        rows = session.scalars(
            select(AuditEventRow).where(AuditEventRow.action == "admin.user_update")
        ).all()
    row = next(row for row in rows if row.resource == target.id)
    assert row.actor == "actor-1"
    assert row.details == {"is_admin": "true"}


def test_audit_failure_rolls_the_mutation_back(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    store = StudyUserStore(factory)
    target = store.create(email="tx-rollback@study.local", password_hash=None)

    try:
        store.apply_user_mutation(
            target.id,
            is_active=False,
            audit=FailingAuditSink(),
            audit_event=AuditEvent(
                actor="actor-1",
                action="admin.user_update",
                resource=target.id,
                outcome="ok",
            ),
        )
    except RuntimeError as error:
        assert "audit store unavailable" in str(error)
    else:  # pragma: no cover - the sink must raise
        raise AssertionError("audit failure did not propagate")

    after = store.get(target.id)
    assert after is not None
    assert after.is_active is True
    with factory() as session:
        assert (
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.action == "admin.user_update",
                    AuditEventRow.resource == target.id,
                )
            ).first()
            is None
        )


def test_last_admin_race_keeps_one_active_admin(tmp_path: Any) -> None:
    app = create_app(_settings(tmp_path))
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    first_store = StudyUserStore(factory)
    second_store = StudyUserStore(factory)
    sink = StudyAuditSink(factory)
    first = first_store.create(email="race-admin-a@study.local", password_hash=None, is_admin=True)
    second = second_store.create(
        email="race-admin-b@study.local", password_hash=None, is_admin=True
    )
    barrier = Barrier(2)

    def demote(store: StudyUserStore, user_id: str) -> str:
        barrier.wait()
        try:
            store.apply_user_mutation(
                user_id,
                is_admin=False,
                guard_last_admin=True,
                audit=sink,
                audit_event=AuditEvent(
                    actor="race",
                    action="admin.user_update",
                    resource=user_id,
                    outcome="ok",
                ),
            )
            return "ok"
        except LastAdminError:
            return "last-admin"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda args: demote(*args),
                [(first_store, first.id), (second_store, second.id)],
            )
        )
    assert sorted(results) == ["last-admin", "ok"]
    active_admins = [user for user in first_store.list() if user.is_admin and user.is_active]
    assert len(active_admins) == 1


def test_admin_routes_use_the_transactional_seam(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    store = StudyUserStore(factory)
    target = store.create(email="tx-route@study.local", password_hash=None)
    _cookie, _csrf, _profile = mint_session(app, email="tx-admin@study.local")
    admin = login_admin(app)

    prove(admin, "grant_admin")
    promoted = admin.patch(
        f"/api/v1/admin/users/{target.id}",
        json={"is_admin": True},
        headers=echo(admin),
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["is_admin"] is True

    prove(admin, "role_change")
    demoted = admin.patch(
        f"/api/v1/admin/users/{target.id}",
        json={"is_admin": False},
        headers=echo(admin),
    )
    assert demoted.status_code == 200, demoted.text
    assert demoted.json()["is_admin"] is False

    prove(admin, "reset_credential")
    reset = admin.post(
        f"/api/v1/admin/users/{target.id}/reset-password",
        json={"new_password": "new-password-456"},
        headers=echo(admin),
    )
    assert reset.status_code == 204, reset.text
    prove(admin, "force_logout")
    logout = admin.post(f"/api/v1/admin/users/{target.id}/force-logout", headers=echo(admin))
    assert logout.status_code == 204, logout.text

    with factory() as session:
        actions = {
            row.action
            for row in session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.resource == target.id,
                    AuditEventRow.action.in_(
                        ["admin.user_update", "admin.password_reset", "admin.force_logout"]
                    ),
                )
            )
        }
    assert actions == {
        "admin.user_update",
        "admin.password_reset",
        "admin.force_logout",
    }
