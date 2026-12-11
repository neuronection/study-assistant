"""Instance AI-config route gate (plan 88a §4.2 / plan 87 P0.2).

Every write/provider/test/probe/detect/remote-model route is admin-only;
user-safe effective reads stay available; course task overrides are
course-owner scoped with hidden-404 for a foreign course.
"""

from __future__ import annotations

from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.domain.models import AuditEvent, Course


def plain_client(app: FastAPI, email: str) -> tuple[TestClient, str]:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    client = AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )
    return client, profile


def course_for(app: FastAPI, profile_id: str, title: str) -> str:
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        course = Course(profile_id=profile_id, title=title)
        session.add(course)
        session.commit()
        return str(course.id)


def test_non_admin_gets_403_on_every_instance_config_route(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    plain, _profile = plain_client(app, "ai-plain@study.local")
    blocked = [
        ("get", "/api/v1/providers", None),
        (
            "post",
            "/api/v1/providers",
            {"name": "x", "type": "openai_compatible", "base_url": "https://example.test/v1"},
        ),
        ("patch", "/api/v1/providers/missing", {"name": "x"}),
        ("delete", "/api/v1/providers/missing", None),
        ("post", "/api/v1/providers/openai/setup", {"api_key": "sk-test"}),
        ("put", "/api/v1/providers/missing/set-default", {"model_name": "m"}),
        ("get", "/api/v1/providers/detect-local", None),
        ("post", "/api/v1/providers/missing/test", None),
        ("post", "/api/v1/providers/missing/models", None),
        ("get", "/api/v1/providers/missing/remote-models", None),
        (
            "post",
            "/api/v1/models",
            {"provider_id": "missing", "external_id": "m"},
        ),
        ("patch", "/api/v1/models/missing", {"label": "x"}),
        ("delete", "/api/v1/models/missing", None),
        ("put", "/api/v1/tasks/defaults/text", {"model_id": None}),
        ("put", "/api/v1/tasks/text/budget", {"monthly_cap_usd": 1}),
        ("put", "/api/v1/tasks/chat", {"model_id": None}),
    ]
    for method, path, body in blocked:
        response = getattr(plain, method)(path, json=body) if body is not None else getattr(
            plain, method
        )(path)
        assert response.status_code == 403, (
            f"{method.upper()} {path}: {response.status_code} {response.text}"
        )
    # Non-admin never sees the instance provider list (key metadata).
    assert plain.get("/api/v1/providers").status_code == 403


def test_user_safe_effective_reads_still_work(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    plain, _profile = plain_client(app, "ai-reader@study.local")
    for path in (
        "/api/v1/providers/presets",
        "/api/v1/models",
        "/api/v1/tasks",
        "/api/v1/tasks/defaults",
    ):
        response = plain.get(path)
        assert response.status_code == 200, f"{path}: {response.text}"


def test_course_task_overrides_are_course_owner_scoped(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner, owner_profile = plain_client(app, "ai-owner@study.local")
    other, other_profile = plain_client(app, "ai-other@study.local")
    own_course = course_for(app, owner_profile, "Owned")
    other_course = course_for(app, other_profile, "Other")

    assert owner.get(f"/api/v1/courses/{own_course}/tasks").status_code == 200
    assert owner.get(f"/api/v1/courses/{own_course}/tasks/defaults").status_code == 200
    saved = owner.put(
        f"/api/v1/courses/{own_course}/tasks/chat", json={"model_id": None}
    )
    assert saved.status_code == 200, saved.text
    default = owner.put(
        f"/api/v1/courses/{own_course}/tasks/defaults/text", json={"model_id": None}
    )
    assert default.status_code == 200, default.text

    # foreign course: hidden-404 on every course-task path
    assert owner.get(f"/api/v1/courses/{other_course}/tasks").status_code == 404
    assert owner.get(f"/api/v1/courses/{other_course}/tasks/defaults").status_code == 404
    assert (
        owner.put(f"/api/v1/courses/{other_course}/tasks/chat", json={"model_id": None}).status_code
        == 404
    )
    assert (
        owner.put(
            f"/api/v1/courses/{other_course}/tasks/defaults/text", json={"model_id": None}
        ).status_code
        == 404
    )

    # admin may manage any course's overrides
    assert client.get(f"/api/v1/courses/{other_course}/tasks").status_code == 200
    admin_put = client.put(
        f"/api/v1/courses/{other_course}/tasks/chat", json={"model_id": None}
    )
    assert admin_put.status_code == 200
    assert other


def test_ai_config_mutations_are_audited_without_key_material(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    secret = "sk-audit-secret-material"
    created = client.post(
        "/api/v1/providers",
        json={
            "name": "Audit provider",
            "type": "openai_compatible",
            "base_url": "https://example.test/v1",
            "api_key": secret,
        },
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]

    model = client.post(
        "/api/v1/models",
        json={"provider_id": provider_id, "external_id": "audit-model"},
    )
    assert model.status_code == 201, model.text
    model_id = model.json()["id"]

    assert (
        client.put("/api/v1/tasks/defaults/text", json={"model_id": model_id}).status_code
        == 200
    )
    assert (
        client.put("/api/v1/tasks/chat", json={"model_id": model_id}).status_code == 200
    )
    assert (
        client.put("/api/v1/tasks/chat/budget", json={"monthly_cap_usd": 1}).status_code
        == 200
    )
    assert client.delete(f"/api/v1/models/{model_id}").status_code == 204
    assert client.delete(f"/api/v1/providers/{provider_id}").status_code == 204

    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        rows = session.scalars(
            select(AuditEvent).where(AuditEvent.action.like("admin.ai.%"))
        ).all()
    actions = {row.action for row in rows}
    assert {
        "admin.ai.provider_create",
        "admin.ai.model_create",
        "admin.ai.task_default",
        "admin.ai.task_update",
        "admin.ai.task_budget",
        "admin.ai.model_delete",
        "admin.ai.provider_delete",
    } <= actions
    serialized = " ".join(
        f"{row.actor} {row.action} {row.resource} {row.outcome}" for row in rows
    )
    assert secret not in serialized
    assert "api_key" not in serialized


def test_admin_flow_stays_green(client: TestClient) -> None:
    presets = client.get("/api/v1/providers/presets")
    assert presets.status_code == 200
    assert "openai" in presets.json() or "gemini" in presets.json()
    budget = client.put("/api/v1/tasks/chat/budget", json={"monthly_cap_usd": 2})
    assert budget.status_code == 200, budget.text
    assert budget.json()["monthly_cap_usd"] == 2
