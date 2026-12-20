"""Personal /me/ai API, admin isolation and course redaction (plan 243 T3)."""

from __future__ import annotations

import base64
from typing import Any, cast

import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.providers import RemoteModel
from app.core import secrets as app_secrets
from app.domain.models import (
    AiModel,
    AuditEvent,
    Provider,
    TaskAssignment,
    User,
    UserProfile,
    UserTaskAssignment,
)

FAKE_MODELS = [
    RemoteModel(external_id="gpt-6.1-sol", caps=("text", "vision", "tools")),
    RemoteModel(external_id="text-embedding-3-small", caps=("embeddings",)),
]


@pytest.fixture(autouse=True)
def fake_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.providers import service as service_module
    from app.ai.providers import setup as setup_module
    from app.api import my_ai_settings

    def fake(
        provider_type: str,
        base_url: str,
        api_key: str | None,
        transport: object = None,
    ) -> list[RemoteModel]:
        return list(FAKE_MODELS)

    monkeypatch.setattr(setup_module, "fetch_remote_models", fake)
    monkeypatch.setattr(service_module, "fetch_remote_models", fake)
    monkeypatch.setattr(my_ai_settings, "fetch_remote_models", fake)


def plain_client(app: FastAPI, email: str, *, is_admin: bool = False) -> TestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=is_admin)
    return AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def create_system_model(client: TestClient, external_id: str = "sys-text") -> dict[str, Any]:
    provider = client.post(
        "/api/v1/providers",
        json={
            "name": f"System {external_id}",
            "type": "openai_compatible",
            "base_url": "http://localhost:1/v1",
            "api_key": "sys-secret-key",
        },
    )
    assert provider.status_code == 201, provider.text
    model = client.post(
        "/api/v1/models",
        json={
            "provider_id": provider.json()["id"],
            "external_id": external_id,
            "caps": ["text"],
        },
    )
    assert model.status_code == 201, model.text
    return {"provider": provider.json(), "model": model.json()}


def personal_setup(client: TestClient, key: str = "sk-personal-secret") -> dict[str, Any]:
    response = client.post(
        "/api/v1/me/ai/providers/openai/setup",
        json={"api_key": key},
    )
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


def test_personal_setup_preset_only_and_scope_flags(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    user = plain_client(app, "personal-setup@study.local")
    created = personal_setup(user, key="sk-personal-setup-secret")
    provider = created["provider"]
    assert provider["scope"] == "user"
    assert created["assigned_embeddings_model"] is None
    assert "sk-personal-setup-secret" not in str(created)
    with app.state.session_factory() as session:
        row = session.get(Provider, provider["id"])
        assert row is not None
        assert row.scope == "user"
        assert row.user_id is not None
        assert row.keyring_ref == f"user:{row.user_id}:provider:{row.id}"
        assert app_secrets.get_secret(row.keyring_ref) == "sk-personal-setup-secret"
        model_rows = list(session.scalars(select(AiModel).where(AiModel.provider_id == row.id)))
        assert not any("embeddings" in (model.caps or []) for model in model_rows)

    local = user.post(
        "/api/v1/me/ai/providers/ollama/setup",
        json={"api_key": ""},
    )
    assert local.status_code == 422

    embeddings = user.post(
        "/api/v1/me/ai/providers/openai/setup",
        json={"api_key": "sk-x", "options": {"bind_embeddings": True}},
    )
    assert embeddings.status_code == 422

    # Custom/local create/edit is absent or rejected.
    assert user.post(
        "/api/v1/me/ai/providers",
        json={"name": "X", "type": "openai_compatible", "base_url": "http://x"},
    ).status_code in (404, 405)
    patched_base = user.patch(
        f"/api/v1/me/ai/providers/{provider['id']}",
        json={"base_url": "http://attacker.test/v1"},
    )
    assert patched_base.status_code == 422
    patched_scope = user.patch(
        f"/api/v1/me/ai/providers/{provider['id']}",
        json={"scope": "system"},
    )
    assert patched_scope.status_code == 422
    renamed = user.patch(
        f"/api/v1/me/ai/providers/{provider['id']}",
        json={"name": "My OpenAI"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "My OpenAI"


def test_personal_crud_hides_cross_user_and_system_ids(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    system = create_system_model(client)
    owner = plain_client(app, "crud-owner@study.local")
    other = plain_client(app, "crud-other@study.local")
    admin_client = client
    owner_setup = personal_setup(owner)
    other_setup = personal_setup(other)
    owner_provider = owner_setup["provider"]["id"]
    other_provider = other_setup["provider"]["id"]
    with app.state.session_factory() as session:
        owner_provider_row = session.get(Provider, owner_provider)
        assert owner_provider_row is not None
        owner_models = list(
            session.scalars(select(AiModel).where(AiModel.provider_id == owner_provider))
        )
        other_models = list(
            session.scalars(select(AiModel).where(AiModel.provider_id == other_provider))
        )
    owner_model = owner_models[0].id
    other_model = other_models[0].id
    system_provider = system["provider"]["id"]
    system_model = system["model"]["id"]

    # Lists only own rows.
    assert [p["id"] for p in owner.get("/api/v1/me/ai/providers").json()] == [owner_provider]
    # Admin's own list is empty (personal scope only), system list excludes personal.
    assert admin_client.get("/api/v1/me/ai/providers").status_code == 200
    assert admin_client.get("/api/v1/me/ai/providers").json() == []
    system_ids = {row["id"] for row in admin_client.get("/api/v1/providers").json()}
    assert system_provider in system_ids
    assert owner_provider not in system_ids and other_provider not in system_ids

    # Cross-user ids are hidden-404 on every personal mutation/read path.
    assert owner.delete(f"/api/v1/me/ai/providers/{other_provider}").status_code == 404
    assert (
        owner.patch(
            f"/api/v1/me/ai/providers/{other_provider}", json={"name": "Hijack"}
        ).status_code
        == 404
    )
    assert owner.post(f"/api/v1/me/ai/providers/{other_provider}/test").status_code == 404
    assert owner.post(f"/api/v1/me/ai/providers/{other_provider}/models").status_code == 404
    assert owner.get(f"/api/v1/me/ai/providers/{other_provider}/remote-models").status_code == 404
    assert (
        owner.put(
            f"/api/v1/me/ai/providers/{other_provider}/set-default",
            json={"model_name": "gpt-6.1-sol"},
        ).status_code
        == 404
    )
    assert (
        owner.patch(f"/api/v1/me/ai/models/{other_model}", json={"enabled": False}).status_code
        == 404
    )
    assert owner.delete(f"/api/v1/me/ai/models/{other_model}").status_code == 404
    # System-owned ids are also not personal-owned.
    assert owner.delete(f"/api/v1/me/ai/providers/{system_provider}").status_code == 404
    assert (
        owner.patch(f"/api/v1/me/ai/models/{system_model}", json={"enabled": False}).status_code
        == 404
    )

    # Personal set-default, model discovery, remote listing and test stay
    # scoped to the owned provider; embeddings are not offered.
    set_default = owner.put(
        f"/api/v1/me/ai/providers/{owner_provider}/set-default",
        json={"model_name": "gpt-6.1-sol", "task": "chat"},
    )
    assert set_default.status_code == 200, set_default.text
    assert set_default.json()["model_label"] == "gpt-6.1-sol"
    assert set_default.json()["has_override"] is True
    remote = owner.get(f"/api/v1/me/ai/providers/{owner_provider}/remote-models")
    assert remote.status_code == 200
    assert [item["external_id"] for item in remote.json()] == ["gpt-6.1-sol"]
    discovered = owner.post(f"/api/v1/me/ai/providers/{owner_provider}/models")
    assert discovered.status_code == 200, discovered.text
    assert all("embeddings" not in model["caps"] for model in discovered.json())
    tested = owner.post(f"/api/v1/me/ai/providers/{owner_provider}/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["status"]["ok"] is True

    # Admin system routes cannot address personal rows (404 before any step-up).
    assert (
        admin_client.patch(
            f"/api/v1/providers/{owner_provider}", json={"name": "System hijack"}
        ).status_code
        == 404
    )
    assert admin_client.delete(f"/api/v1/providers/{owner_provider}").status_code == 404
    assert admin_client.post(f"/api/v1/providers/{owner_provider}/test").status_code == 404
    assert admin_client.get(f"/api/v1/providers/{owner_provider}/remote-models").status_code == 404
    assert admin_client.post(f"/api/v1/providers/{owner_provider}/models").status_code == 404
    assert (
        admin_client.post(
            "/api/v1/models",
            json={"provider_id": owner_provider, "external_id": "m"},
        ).status_code
        == 404
    )
    assert (
        admin_client.patch(f"/api/v1/models/{owner_model}", json={"label": "hijack"}).status_code
        == 404
    )
    assert admin_client.delete(f"/api/v1/models/{owner_model}").status_code == 404
    assert admin_client.put("/api/v1/tasks/chat", json={"model_id": owner_model}).status_code == 422
    assert admin_client.get("/api/v1/models", params={"provider_id": owner_provider}).json() == []

    # Personal model CRUD rejects embeddings and never leaks others.
    bad_caps = owner.post(
        "/api/v1/me/ai/models",
        json={
            "provider_id": owner_provider,
            "external_id": "my-embed",
            "caps": ["embeddings"],
        },
    )
    assert bad_caps.status_code == 422
    new_model = owner.post(
        "/api/v1/me/ai/models",
        json={
            "provider_id": owner_provider,
            "external_id": "my-new-model",
            "caps": ["text"],
        },
    )
    assert new_model.status_code == 201, new_model.text
    patched = owner.patch(
        f"/api/v1/me/ai/models/{new_model.json()['id']}",
        json={"label": "Mine"},
    )
    assert patched.status_code == 200
    assert patched.json()["label"] == "Mine"
    assert owner.delete(f"/api/v1/me/ai/models/{new_model.json()['id']}").status_code == 204


def test_personal_tasks_defaults_overrides_and_audit(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    system = create_system_model(client, "sys-chat")
    client.put(
        "/api/v1/tasks/defaults/text",
        json={"model_id": system["model"]["id"]},
    )
    owner = plain_client(app, "tasks-owner@study.local")
    other = plain_client(app, "tasks-other@study.local")
    personal_setup(owner, key="sk-tasks-secret-key")
    other_setup = personal_setup(other, key="sk-other-secret-key")
    with app.state.session_factory() as session:
        other_provider = session.get(Provider, other_setup["provider"]["id"])
        assert other_provider is not None
        other_model = session.scalars(
            select(AiModel).where(AiModel.provider_id == other_provider.id)
        ).first()
        assert other_model is not None
        other_model_id = other_model.id
        owner_user_id = session.scalars(
            select(User.id).where(User.email == "tasks-owner@study.local")
        ).one()

    # Non-admin reads personal tasks/defaults; embeddings is omitted.
    tasks = owner.get("/api/v1/me/ai/tasks")
    assert tasks.status_code == 200, tasks.text
    body = tasks.json()
    assert {item["task"] for item in body} >= {"chat", "ocr", "quizgen"}
    chat = next(item for item in body if item["task"] == "chat")
    assert chat["scope"] == "user"
    defaults = owner.get("/api/v1/me/ai/tasks/defaults")
    assert defaults.status_code == 200, defaults.text
    assert "embeddings" not in {item["requires"] for item in defaults.json()}

    # Personal chat override from a system model; then cleared by nulls.
    put = owner.put(
        "/api/v1/me/ai/tasks/chat",
        json={"model_id": system["model"]["id"], "fallback_model_id": None},
    )
    assert put.status_code == 200, put.text
    assert put.json()["model_id"] == system["model"]["id"]
    assert put.json()["model_label"] == "sys-chat"
    assert put.json()["has_override"] is True
    with app.state.session_factory() as session:
        row = session.get(UserTaskAssignment, (owner_user_id, "chat"))
        assert row is not None and row.model_id == system["model"]["id"]
    cleared = owner.put(
        "/api/v1/me/ai/tasks/chat",
        json={"model_id": None, "fallback_model_id": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["model_id"] is None
    with app.state.session_factory() as session:
        assert session.get(UserTaskAssignment, (owner_user_id, "chat")) is None

    # Foreign model hidden-404; embeddings rejected; scope/owner fields denied.
    foreign = owner.put(
        "/api/v1/me/ai/tasks/chat",
        json={"model_id": other_model_id},
    )
    assert foreign.status_code == 404
    emb = owner.put(
        "/api/v1/me/ai/tasks/embeddings",
        json={"model_id": system["model"]["id"]},
    )
    assert emb.status_code == 422
    scope_extra = owner.put(
        "/api/v1/me/ai/tasks/chat",
        json={"model_id": system["model"]["id"], "scope": "system"},
    )
    assert scope_extra.status_code == 422

    # Personal defaults: single slot rejection, clearing, own model accepted.
    fallback_rejected = owner.put(
        "/api/v1/me/ai/tasks/defaults/text",
        json={"model_id": system["model"]["id"], "fallback_model_id": system["model"]["id"]},
    )
    assert fallback_rejected.status_code == 422
    emb_default = owner.put(
        "/api/v1/me/ai/tasks/defaults/embeddings",
        json={"model_id": system["model"]["id"]},
    )
    assert emb_default.status_code == 422
    own_model_id = owner.get("/api/v1/me/ai/models").json()[0]["id"]
    own_default = owner.put(
        "/api/v1/me/ai/tasks/defaults/text",
        json={"model_id": own_model_id},
    )
    assert own_default.status_code == 200, own_default.text
    assert own_default.json()["model_id"] == own_model_id
    assert own_default.json()["has_override"] is True
    clear_default = owner.put(
        "/api/v1/me/ai/tasks/defaults/text",
        json={"model_id": None, "fallback_model_id": None},
    )
    assert clear_default.status_code == 200
    assert clear_default.json()["model_id"] is None
    assert clear_default.json()["inherited_model_id"] == system["model"]["id"]

    # No budget route in personal surface.
    no_budget = owner.put("/api/v1/me/ai/tasks/chat/budget", json={"monthly_cap_usd": 1})
    assert no_budget.status_code in (404, 405)

    # Non-admin system config writes stay 403.
    assert (
        owner.post(
            "/api/v1/providers",
            json={"name": "x", "type": "openai", "base_url": "https://x"},
        ).status_code
        == 403
    )
    assert owner.put("/api/v1/tasks/chat", json={"model_id": None}).status_code == 403

    # Personal mutation audit rows are redacted.
    with app.state.session_factory() as session:
        rows = list(session.scalars(select(AuditEvent).where(AuditEvent.action.like("ai.user.%"))))
    assert rows
    serialized = " ".join(f"{row.actor} {row.action} {row.resource} {row.outcome}" for row in rows)
    assert "sk-tasks-secret-key" not in serialized
    assert "gpt-6.1-sol" not in serialized
    assert "sys-secret-key" not in serialized


def test_personal_onboarding_and_admin_personal_scope_isolated(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    create_system_model(client, "onboard-system")
    owner = plain_client(app, "onboard-personal@study.local")
    fresh = owner.get("/api/v1/onboarding/state").json()
    assert fresh["has_provider"] is False
    assert fresh["has_system_ai"] is True
    personal_setup(owner, key="sk-onboard-key")
    after = owner.get("/api/v1/onboarding/state").json()
    assert after["has_provider"] is True
    assert after["has_enabled_model"] is True
    assert "text" in after["defaults_set"]
    assert "embeddings" not in after["defaults_set"]
    assert after["has_system_ai"] is True

    # Admin calling /me/ai manages only their own account, never the user's.
    admin_personal = client.get("/api/v1/me/ai/providers")
    assert admin_personal.status_code == 200
    assert admin_personal.json() == []
    admin_own = create_system_model(client, "admin-personal-base")
    assert admin_own["provider"]["scope"] == "system"
    # System admin's /me/ai task override does not touch system assignments.
    admin_override = client.put(
        "/api/v1/me/ai/tasks/chat",
        json={"model_id": admin_own["model"]["id"]},
    )
    assert admin_override.status_code == 200
    system_tasks = client.get("/api/v1/tasks").json()
    chat = next(item for item in system_tasks if item["task"] == "chat")
    assert chat["model_id"] is None


def test_course_routes_redact_foreign_personal_labels_and_reject_personal_choice(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "course-redact-owner@study.local")
    owner_setup = personal_setup(owner, key="sk-course-owner-key")
    with app.state.session_factory() as session:
        owner_provider = session.get(Provider, owner_setup["provider"]["id"])
        assert owner_provider is not None
        owner_model = session.scalars(
            select(AiModel).where(AiModel.provider_id == owner_provider.id)
        ).first()
        assert owner_model is not None
        owner_model_id = owner_model.id
        owner_model_label = owner_model.label
        owner_fallback = AiModel(
            provider_id=owner_provider.id,
            external_id="owner-fallback",
            label="Owner fallback model",
            caps=["text"],
            enabled=True,
        )
        session.add(owner_fallback)
        session.flush()
        owner_fallback_id = owner_fallback.id
        owner_fallback_label = owner_fallback.label
        session.commit()
    # Create course through owner's profile.
    created = owner.post("/api/v1/courses", json={"title": "Redaction course"})
    assert created.status_code == 201, created.text
    course_id = created.json()["id"]
    saved = owner.put(
        f"/api/v1/courses/{course_id}/tasks/chat",
        json={"model_id": owner_model_id, "fallback_model_id": owner_fallback_id},
    )
    assert saved.status_code == 200, saved.text
    saved_body = saved.json()
    assert saved_body["is_owner"] is True
    assert saved_body["has_override"] is True
    assert saved_body["model_label"] == owner_model_label
    assert saved_body["model_scope"] == "user"
    assert saved_body["fallback_model_label"] == owner_fallback_label
    assert saved_body["fallback_scope"] == "user"

    # Foreign admin sees personal labels/IDs redacted, but can still manage
    # the course with system models only.
    owner_personal_default = owner.put(
        "/api/v1/me/ai/tasks/defaults/text",
        json={"model_id": owner_model_id},
    )
    assert owner_personal_default.status_code == 200, owner_personal_default.text
    admin_view = client.get(f"/api/v1/courses/{course_id}/tasks")
    assert admin_view.status_code == 200, admin_view.text
    chat = next(row for row in admin_view.json() if row["task"] == "chat")
    assert chat["is_owner"] is False
    assert chat["has_override"] is True
    assert chat["model_id"] is None
    assert chat["fallback_model_id"] is None
    assert chat["model_label"] is None
    assert chat["fallback_model_label"] is None
    assert chat["model_scope"] is None
    assert chat["fallback_scope"] is None
    assert chat["global_model_label"] is None
    assert chat["global_fallback_model_label"] is None
    assert chat["global_model_scope"] is None
    assert chat["global_fallback_model_scope"] is None
    admin_defaults = client.get(f"/api/v1/courses/{course_id}/tasks/defaults")
    assert admin_defaults.status_code == 200, admin_defaults.text
    text_default = next(row for row in admin_defaults.json() if row["requires"] == "text")
    assert text_default["is_owner"] is False
    assert text_default["has_override"] is False
    assert text_default["model_id"] is None
    assert text_default["model_label"] is None
    assert text_default["model_scope"] is None
    assert text_default["global_model_label"] is None
    assert text_default["global_model_scope"] is None
    for response_text in (admin_view.text, admin_defaults.text):
        assert owner_model_id not in response_text
        assert owner_model_label not in response_text
        assert owner_fallback_id not in response_text
        assert owner_fallback_label not in response_text

    owner_defaults = owner.get(f"/api/v1/courses/{course_id}/tasks/defaults")
    owner_text_default = next(row for row in owner_defaults.json() if row["requires"] == "text")
    assert owner_text_default["is_owner"] is True
    assert owner_text_default["global_model_label"] == owner_model_label
    assert owner_text_default["global_model_scope"] == "user"

    rejected_personal = client.put(
        f"/api/v1/courses/{course_id}/tasks/chat",
        json={"model_id": owner_model_id},
    )
    assert rejected_personal.status_code == 422

    admin_personal = create_system_model(client, "admin-p-controller")
    admin_own_setup = personal_setup(client, key="sk-admin-own-key")
    with app.state.session_factory() as session:
        admin_provider = session.get(Provider, admin_own_setup["provider"]["id"])
        assert admin_provider is not None
        admin_model = session.scalars(
            select(AiModel).where(AiModel.provider_id == admin_provider.id)
        ).first()
        assert admin_model is not None
        admin_model_id = admin_model.id
        system_model_id = admin_personal["model"]["id"]
    # Foreign admin cannot select their own personal model either.
    assert (
        client.put(
            f"/api/v1/courses/{course_id}/tasks/chat",
            json={"model_id": admin_model_id},
        ).status_code
        == 422
    )
    # But system models are fine for a foreign admin.
    system_ok = client.put(
        f"/api/v1/courses/{course_id}/tasks/defaults/text",
        json={"model_id": system_model_id},
    )
    assert system_ok.status_code == 200, system_ok.text
    # Owner sees their own personal label in defaults? This is a system default
    # row now, so visible; owner override remains labeled.
    owner_view = owner.get(f"/api/v1/courses/{course_id}/tasks")
    chat_owner = next(row for row in owner_view.json() if row["task"] == "chat")
    assert chat_owner["is_owner"] is True
    assert chat_owner["model_id"] == owner_model_id
    assert chat_owner["model_label"] == owner_model_label
    assert chat_owner["model_scope"] == "user"
    assert chat_owner["fallback_model_id"] == owner_fallback_id
    assert chat_owner["fallback_model_label"] == owner_fallback_label
    assert chat_owner["fallback_scope"] == "user"
    owner_defaults_after = owner.get(f"/api/v1/courses/{course_id}/tasks/defaults")
    text_after = next(row for row in owner_defaults_after.json() if row["requires"] == "text")
    assert text_after["is_owner"] is True
    assert text_after["has_override"] is True
    assert text_after["model_id"] == system_model_id
    assert text_after["model_scope"] == "system"
    assert text_after["global_model_label"] == owner_model_label
    assert text_after["global_model_scope"] == "user"


def test_admin_owner_course_tasks_and_defaults_expose_ownership_and_scopes(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    system = create_system_model(client, "sys-admin-owner-text")
    fallback = client.post(
        "/api/v1/models",
        json={
            "provider_id": system["provider"]["id"],
            "external_id": "sys-admin-owner-fallback",
            "caps": ["text"],
        },
    )
    assert fallback.status_code == 201, fallback.text
    fallback_id = fallback.json()["id"]
    fallback_label = fallback.json()["label"]
    assert (
        client.put(
            "/api/v1/tasks/chat",
            json={"model_id": system["model"]["id"], "fallback_model_id": fallback_id},
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/tasks/defaults/text",
            json={"model_id": system["model"]["id"]},
        ).status_code
        == 200
    )
    created = client.post("/api/v1/courses", json={"title": "Admin owned course"})
    assert created.status_code == 201, created.text
    course_id = created.json()["id"]

    # Before any owner personal default/override, inherited labels carry the
    # system scope for both primary and fallback.
    inherited = next(
        row
        for row in client.get(f"/api/v1/courses/{course_id}/tasks").json()
        if row["task"] == "chat"
    )
    assert inherited["is_owner"] is True
    assert inherited["has_override"] is False
    assert inherited["model_id"] is None
    assert inherited["model_scope"] is None
    assert inherited["global_model_label"] == system["model"]["label"]
    assert inherited["global_model_scope"] == "system"
    assert inherited["global_fallback_model_label"] == fallback_label
    assert inherited["global_fallback_model_scope"] == "system"
    defaults = client.get(f"/api/v1/courses/{course_id}/tasks/defaults").json()
    text_default = next(row for row in defaults if row["requires"] == "text")
    assert text_default["is_owner"] is True
    assert text_default["global_model_scope"] == "system"

    personal = personal_setup(client, key="sk-admin-owner-personal")
    with app.state.session_factory() as session:
        personal_provider = session.get(Provider, personal["provider"]["id"])
        assert personal_provider is not None
        personal_model = session.scalars(
            select(AiModel).where(AiModel.provider_id == personal_provider.id)
        ).first()
        assert personal_model is not None
        personal_model_id = personal_model.id
        personal_model_label = personal_model.label
    personal_default = client.put(
        "/api/v1/me/ai/tasks/defaults/text",
        json={"model_id": personal_model_id},
    )
    assert personal_default.status_code == 200, personal_default.text
    defaults = client.get(f"/api/v1/courses/{course_id}/tasks/defaults").json()
    text_default = next(row for row in defaults if row["requires"] == "text")
    assert text_default["is_owner"] is True
    assert text_default["global_model_label"] == personal_model_label
    assert text_default["global_model_scope"] == "user"

    # An admin who owns the course may select their personal model/default.
    course_default = client.put(
        f"/api/v1/courses/{course_id}/tasks/defaults/text",
        json={"model_id": personal_model_id},
    )
    assert course_default.status_code == 200, course_default.text
    default_body = course_default.json()
    assert default_body["is_owner"] is True
    assert default_body["has_override"] is True
    assert default_body["model_id"] == personal_model_id
    assert default_body["model_label"] == personal_model_label
    assert default_body["model_scope"] == "user"
    assert default_body["global_model_label"] == personal_model_label
    assert default_body["global_model_scope"] == "user"

    # Mixed scopes: owner-personal primary (and inherited user default) plus a
    # system fallback label/scope.
    course_task = client.put(
        f"/api/v1/courses/{course_id}/tasks/chat",
        json={"model_id": personal_model_id, "fallback_model_id": fallback_id},
    )
    assert course_task.status_code == 200, course_task.text
    task_body = course_task.json()
    assert task_body["is_owner"] is True
    assert task_body["has_override"] is True
    assert task_body["model_id"] == personal_model_id
    assert task_body["model_label"] == personal_model_label
    assert task_body["model_scope"] == "user"
    assert task_body["fallback_model_id"] == fallback_id
    assert task_body["fallback_model_label"] == fallback_label
    assert task_body["fallback_scope"] == "system"
    assert task_body["global_model_label"] == personal_model_label
    assert task_body["global_model_scope"] == "user"
    assert task_body["global_fallback_model_label"] == fallback_label
    assert task_body["global_fallback_model_scope"] == "system"
    listed = next(
        row
        for row in client.get(f"/api/v1/courses/{course_id}/tasks").json()
        if row["task"] == "chat"
    )
    assert listed == task_body


def test_personal_ai_ignores_profile_header_and_is_shared_across_profiles(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "header-ai-owner@study.local")
    setup = personal_setup(owner, key="sk-header-ignore-key")
    owner_profile = owner.headers["X-Profile-Id"]
    extra = owner.post("/api/v1/profiles", json={"name": "Second study space"})
    assert extra.status_code == 201, extra.text
    extra_profile = str(extra.json()["id"])
    _cookie, _csrf, foreign_profile = mint_session(
        app, email="header-ai-foreign@study.local", is_admin=False
    )
    expected = [setup["provider"]["id"]]

    try:
        for header in (None, owner_profile, extra_profile, foreign_profile):
            if header is None:
                owner.headers.pop("X-Profile-Id", None)
            else:
                owner.headers["X-Profile-Id"] = header
            providers = owner.get("/api/v1/me/ai/providers")
            assert providers.status_code == 200, (header, providers.text)
            assert [row["id"] for row in providers.json()] == expected
            tasks = owner.get("/api/v1/me/ai/tasks")
            assert tasks.status_code == 200, (header, tasks.text)
            assert "chat" in {row["task"] for row in tasks.json()}
    finally:
        owner.headers["X-Profile-Id"] = owner_profile


def test_deleting_study_profile_keeps_account_profile_and_personal_ai(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "profile-delete-keeps-account@study.local")
    setup = personal_setup(owner, key="sk-profile-delete-keeps-key")
    patched = owner.patch(
        "/api/v1/me/profile",
        json={"fullName": "Kept Name", "bio": "Kept bio", "timezone": "Europe/Athens"},
    )
    assert patched.status_code == 200, patched.text
    before = owner.get("/api/v1/me/profile")
    assert before.status_code == 200, before.text
    user_id = before.json()["userId"]

    extra = owner.post("/api/v1/profiles", json={"name": "Disposable workspace"})
    assert extra.status_code == 201, extra.text
    deleted = owner.delete(f"/api/v1/profiles/{extra.json()['id']}")
    assert deleted.status_code == 204, deleted.text

    after = owner.get("/api/v1/me/profile")
    assert after.status_code == 200, after.text
    assert after.json() == before.json()
    providers = owner.get("/api/v1/me/ai/providers")
    assert providers.status_code == 200, providers.text
    assert [row["id"] for row in providers.json()] == [setup["provider"]["id"]]
    with app.state.session_factory() as session:
        profile = session.get(UserProfile, user_id)
        assert profile is not None
        assert profile.bio == "Kept bio"
        assert profile.timezone == "Europe/Athens"
        user_row = session.get(User, user_id)
        assert user_row is not None
        assert user_row.full_name == "Kept Name"


def test_admin_route_user_row_404_before_step_up(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "before-stepup@study.local")
    setup = personal_setup(owner)
    provider_id = setup["provider"]["id"]
    # Admin session without any proof must still get 404 (not 403) for a
    # personal provider row.
    cookie, csrf, profile = mint_session(
        app, email="proof-less-admin@study.local", is_admin=True, family=True
    )
    proof_less = AnonymousTestClient(
        app, headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile}
    )
    response = proof_less.patch(f"/api/v1/providers/{provider_id}", json={"name": "No"})
    assert response.status_code == 404, response.text

    # set-default likewise resolves the row (404) before asking for proof,
    # and a proof-less admin is refused without mutating any assignment.
    created = client.post(
        "/api/v1/providers",
        json={
            "name": "Set-default system",
            "type": "openai_compatible",
            "base_url": "http://localhost:1/v1",
            "api_key": "sys-key",
        },
    )
    assert created.status_code == 201, created.text
    system_provider = created.json()["id"]
    model = client.post(
        "/api/v1/models",
        json={"provider_id": system_provider, "external_id": "sys-set-default"},
    )
    assert model.status_code == 201, model.text
    missing = proof_less.put(
        f"/api/v1/providers/{provider_id}/set-default",
        json={"model_name": "anything"},
    )
    assert missing.status_code == 404, missing.text
    denied = proof_less.put(
        f"/api/v1/providers/{system_provider}/set-default",
        json={"model_name": "sys-set-default", "task": "chat"},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {"code": "step_up_required", "action": "ai_config"}
    with app.state.session_factory() as session:
        row = session.get(TaskAssignment, "chat")
        assert row is None or row.model_id is None


def test_personal_tasks_never_expose_embeddings_or_system_embedding_labels(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    system = create_system_model(client, "base-text")
    embedding = client.post(
        "/api/v1/models",
        json={
            "provider_id": system["provider"]["id"],
            "external_id": "system-embedding-model",
            "caps": ["embeddings"],
        },
    )
    assert embedding.status_code == 201, embedding.text
    assigned = client.put(
        "/api/v1/tasks/defaults/embeddings",
        json={"model_id": embedding.json()["id"]},
    )
    assert assigned.status_code == 200, assigned.text
    owner = plain_client(app, "embeddings-hidden@study.local")
    personal_setup(owner)
    tasks = owner.get("/api/v1/me/ai/tasks")
    assert tasks.status_code == 200, tasks.text
    rows = tasks.json()
    assert all(row["task"] != "embeddings" for row in rows)
    assert all(row["requires"] != "embeddings" for row in rows)
    assert "system-embedding-model" not in tasks.text
    defaults = owner.get("/api/v1/me/ai/tasks/defaults")
    assert defaults.status_code == 200, defaults.text
    assert all(row["requires"] != "embeddings" for row in defaults.json())
    assert "system-embedding-model" not in defaults.text


def test_ocr_endpoints_use_personal_notes_ocr_override(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "ocr-owner@study.local")
    personal_setup(owner, key="sk-ocr-owner-key")
    personal_model = owner.get("/api/v1/me/ai/models").json()[0]
    assigned = owner.put(
        "/api/v1/me/ai/tasks/notes_ocr",
        json={"model_id": personal_model["id"]},
    )
    assert assigned.status_code == 200, assigned.text
    # There is no system notes_ocr assignment, so only the bound owner's
    # personal override can serve the OCR endpoints.
    captured: list[str | None] = []
    from app.ai.gateway import LLMGateway

    def fake_generate(
        self: LLMGateway,
        task: str,
        messages: list[Any],
        model: Any = None,
        course_id: str | None = None,
        **kwargs: Any,
    ) -> str:
        del task, messages, model, course_id
        captured.append(kwargs.get("owner_user_id"))
        return "$x^2$"

    monkeypatch.setattr(LLMGateway, "generate", fake_generate)
    png = base64.b64encode(b"fakepng").decode()
    quiz = owner.post("/api/v1/quiz/recognize", json={"png_base64": png})
    assert quiz.status_code == 200, quiz.text
    assert quiz.json()["markdown"] == "$x^2$"
    solve = owner.post(
        "/api/v1/solve/recognize",
        files={"file": ("work.png", b"fakepng", "image/png")},
    )
    assert solve.status_code == 200, solve.text
    assert solve.json()["text"] == "$x^2$"
    assert len(captured) == 2
    assert captured[0] is not None and captured[0] == captured[1]
    with app.state.session_factory() as session:
        user_id = session.scalars(
            select(User.id).where(User.email == "ocr-owner@study.local")
        ).one()
        from app.ai.resolution import resolve_task_models

        resolved = resolve_task_models(session, "notes_ocr", owner_user_id=user_id)
        assert resolved.primary.model_id == personal_model["id"]
        system_only = resolve_task_models(session, "notes_ocr")
        assert system_only.primary.model_id is None
    assert captured == [user_id, user_id]


def test_personal_decision_kind_inherited_scope_follows_actual_selected_row(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    provider = client.post(
        "/api/v1/providers",
        json={
            "name": "System decision",
            "type": "decision",
            "base_url": "https://api.typesafe.ai",
            "api_key": "sys-decision-key",
        },
    )
    assert provider.status_code == 201, provider.text
    provider_id = provider.json()["id"]
    system_default = client.post(
        "/api/v1/models",
        json={
            "provider_id": provider_id,
            "external_id": "typesafe/system-default",
            "caps": ["decision"],
            "decision_transport": "systemone",
        },
    )
    assert system_default.status_code == 201, system_default.text
    system_kind = client.post(
        "/api/v1/models",
        json={
            "provider_id": provider_id,
            "external_id": "typesafe/system-kind",
            "caps": ["decision"],
            "decision_transport": "systemone",
        },
    )
    assert system_kind.status_code == 201, system_kind.text
    set_default = client.put(
        "/api/v1/tasks/defaults/decision",
        json={"model_id": system_default.json()["id"]},
    )
    assert set_default.status_code == 200, set_default.text

    owner = plain_client(app, "decision-scope@study.local")
    setup = personal_setup(owner, key="sk-decision-owner-key")
    personal_provider = setup["provider"]["id"]
    personal_model = owner.post(
        "/api/v1/me/ai/models",
        json={
            "provider_id": personal_provider,
            "external_id": "owner-decision",
            "caps": ["decision"],
            "decision_transport": "systemone",
        },
    )
    assert personal_model.status_code == 201, personal_model.text

    def kind_row() -> dict[str, Any]:
        response = owner.get("/api/v1/me/ai/tasks/defaults")
        assert response.status_code == 200, response.text
        return next(row for row in response.json() if row["requires"] == "decision:tool-dispatch")

    # System decision default only: inherited scope is honestly system.
    row = kind_row()
    assert row["inherited_scope"] == "system"
    assert row["effective_model_id"] == system_default.json()["id"]
    assert row["inherited_model_id"] == system_default.json()["id"]

    # A system kind override wins for the empty personal kind row.
    kind_assigned = client.put(
        "/api/v1/tasks/defaults/decision:tool-dispatch",
        json={"model_id": system_kind.json()["id"]},
    )
    assert kind_assigned.status_code == 200, kind_assigned.text
    row = kind_row()
    assert row["inherited_scope"] == "system"
    assert row["effective_model_id"] == system_kind.json()["id"]

    # The owner's own decision default shadows both system rows.
    user_default = owner.put(
        "/api/v1/me/ai/tasks/defaults/decision",
        json={"model_id": personal_model.json()["id"]},
    )
    assert user_default.status_code == 200, user_default.text
    row = kind_row()
    assert row["inherited_scope"] == "user"
    assert row["effective_model_id"] == personal_model.json()["id"]
    assert row["inherited_model_id"] == personal_model.json()["id"]


def test_foreign_course_ids_rejected_before_ai_resolution(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = plain_client(app, "foreign-course-owner@study.local")
    setup = personal_setup(owner, key="sk-foreign-owner-key")
    provider_id = setup["provider"]["id"]
    with app.state.session_factory() as session:
        provider = session.get(Provider, provider_id)
        assert provider is not None
        model = session.scalars(select(AiModel).where(AiModel.provider_id == provider_id)).first()
        assert model is not None
        owner_user_id = str(provider.user_id)
        model_id = model.id
    course = owner.post("/api/v1/courses", json={"title": "Owned by A"})
    assert course.status_code == 201, course.text
    course_id = course.json()["id"]
    # A's personal default/task override pins A's provider credential.
    assigned = owner.put(
        f"/api/v1/courses/{course_id}/tasks/chat",
        json={"model_id": model_id},
    )
    assert assigned.status_code == 200, assigned.text

    intruder = plain_client(app, "foreign-course-intruder@study.local")
    with app.state.session_factory() as session:
        from app.ai.resolution import ScopeMismatchError, resolve_task_models

        intruder_user_id = _intruder_user_id(session, "foreign-course-intruder@study.local")
        assert intruder_user_id != owner_user_id
        with pytest.raises(ScopeMismatchError):
            resolve_task_models(
                session,
                "chat",
                owner_user_id=intruder_user_id,
                course_id=course_id,
            )
    checked = [
        (
            "/api/v1/ai/editor/transform",
            {"text": "Rewrite", "course_id": course_id},
        ),
        ("/api/v1/quiz/generate", {"course_id": course_id, "count": 1}),
        ("/api/v1/flashcards/generate", {"course_id": course_id, "count": 1}),
        ("/api/v1/notes/compose", {"course_id": course_id}),
        ("/api/v1/exercises/generate", {"course_id": course_id, "kind": "multi_step"}),
        ("/api/v1/chat/sessions", {"course_id": course_id}),
    ]
    for path, body in checked:
        response = intruder.post(path, json=body)
        assert response.status_code in (404, 422), (path, response.status_code, response.text)
        assert response.status_code == 404, (path, response.text)
    foreign_editor = intruder.post(
        "/api/v1/ai/editor/transform",
        json={"text": "Rewrite", "course_id": course_id},
    )
    assert foreign_editor.status_code == 404
    assert model_id
    # A's credential was not mutated or deleted by the refused attempts.
    with app.state.session_factory() as session:
        assert app_secrets.get_secret(f"user:{owner_user_id}:provider:{provider_id}") == (
            "sk-foreign-owner-key"
        )
        assert session.get(Provider, provider_id) is not None


def _intruder_user_id(session: Any, email: str) -> str:
    return str(session.scalars(select(User.id).where(User.email == email)).one())
