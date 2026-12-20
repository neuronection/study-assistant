"""Task scope policy audit (plan 260 T5).

Pins the explicit ``TaskDef.scope_policy`` classification, system-only
resolution (personal/course layers and stray rows ignored), personal/course
surface omission/rejection, user-overridable precedence, and the registered
``mcp_tool_call`` ledger task.
"""

from __future__ import annotations

from dataclasses import MISSING, fields
from typing import Any
from uuid import uuid4

import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.decide.types import DECISION_SLOTS
from app.ai.mcp_client import audit_mcp_invocation
from app.ai.providers import (
    ProviderError,
    RemoteModel,
    assign_course_default_task,
    assign_course_task,
    assign_user_default_task,
    assign_user_task,
)
from app.ai.resolution import (
    COURSE_TASK,
    SYSTEM_DEFAULT,
    SYSTEM_TASK,
    USER_DEFAULT,
    USER_TASK,
    resolve_task_models,
)
from app.ai.tasks import (
    MCP_TOOL_CALL_TASK,
    TASK_DEFS,
    TASKS_BY_NAME,
    TaskDef,
    capability_scope_policy,
    default_scope_policy,
)
from app.core import secrets
from app.core.vocab import TaskScopePolicy
from app.domain.models import (
    AiInteraction,
    AiModel,
    Course,
    CourseTaskAssignment,
    DefaultTaskAssignment,
    Profile,
    Provider,
    TaskAssignment,
    User,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
)

SYSTEM_ONLY_TASKS = {"embeddings", MCP_TOOL_CALL_TASK}
USER_OVERRIDABLE_TASKS = {
    "ocr",
    "notes_ocr",
    "description",
    "outline",
    "quizgen",
    "exgen",
    "concepts",
    "tutor",
    "grade",
    "chat",
    "flashcards",
    "material_compose",
    "material_translate",
    "persona_localize",
    "editor_transform",
    "transcribe",
    "tts",
}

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
        del provider_type, base_url, api_key, transport
        return list(FAKE_MODELS)

    monkeypatch.setattr(setup_module, "fetch_remote_models", fake)
    monkeypatch.setattr(service_module, "fetch_remote_models", fake)
    monkeypatch.setattr(my_ai_settings, "fetch_remote_models", fake)


def _user(session: Session, label: str) -> User:
    user = User(email=f"{label}-{uuid4().hex}@study.local", password_hash="x")
    session.add(user)
    session.flush()
    return user


def _profile(session: Session, user: User, name: str = "Default") -> Profile:
    profile = Profile(user_id=user.id, name=name, is_default=True)
    session.add(profile)
    session.flush()
    return profile


def _provider(
    session: Session,
    *,
    scope: str = "system",
    user_id: str | None = None,
) -> Provider:
    provider = Provider(
        name=f"p-{uuid4().hex[:8]}",
        type="openai_compatible",
        base_url="http://localhost/v1",
        keyring_ref="pending",
        scope=scope,
        user_id=user_id,
    )
    session.add(provider)
    session.flush()
    provider.keyring_ref = (
        f"user:{user_id}:provider:{provider.id}" if scope == "user" else f"provider:{provider.id}"
    )
    secrets.set_secret(provider.keyring_ref, "test-key")
    session.flush()
    return provider


def _model(
    session: Session,
    provider: Provider,
    external_id: str,
    *,
    caps: list[str] | None = None,
) -> AiModel:
    model = AiModel(
        provider_id=provider.id,
        external_id=external_id,
        label=external_id,
        caps=caps or ["text"],
        enabled=True,
        missing=False,
    )
    session.add(model)
    session.flush()
    return model


def plain_client(app: FastAPI, email: str, *, is_admin: bool = False) -> TestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=is_admin)
    return AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def create_system_model(client: TestClient, external_id: str, caps: list[str]) -> dict[str, Any]:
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
            "caps": caps,
        },
    )
    assert model.status_code == 201, model.text
    return {"provider": provider.json(), "model": model.json()}


def test_task_registry_declares_explicit_scope_policy() -> None:
    assert {task.task for task in TASK_DEFS} == set(TASKS_BY_NAME)
    system_only = {
        task.task for task in TASK_DEFS if task.scope_policy is TaskScopePolicy.SYSTEM_ONLY
    }
    user_overridable = {
        task.task for task in TASK_DEFS if task.scope_policy is TaskScopePolicy.USER_OVERRIDABLE
    }
    assert system_only == SYSTEM_ONLY_TASKS
    assert user_overridable == USER_OVERRIDABLE_TASKS
    assert len(TASK_DEFS) == 19
    assert TASKS_BY_NAME["embeddings"].scope_policy is TaskScopePolicy.SYSTEM_ONLY
    assert TASKS_BY_NAME[MCP_TOOL_CALL_TASK].scope_policy is TaskScopePolicy.SYSTEM_ONLY
    assert TASKS_BY_NAME["persona_localize"].scope_policy is TaskScopePolicy.USER_OVERRIDABLE

    policy_field = next(field for field in fields(TaskDef) if field.name == "scope_policy")
    assert policy_field.default is MISSING
    assert policy_field.kw_only is True
    with pytest.raises(TypeError):
        TaskDef("future_task", "missing policy", "text")  # type: ignore[call-arg]


def test_default_and_decision_scope_policy_follow_task_policy() -> None:
    assert default_scope_policy("embeddings") is TaskScopePolicy.SYSTEM_ONLY
    assert capability_scope_policy("embeddings") is TaskScopePolicy.SYSTEM_ONLY
    for requires in ("text", "vision", "stt", "tts", "decision", *DECISION_SLOTS):
        assert default_scope_policy(requires) is TaskScopePolicy.USER_OVERRIDABLE
        assert capability_scope_policy(requires) is TaskScopePolicy.USER_OVERRIDABLE


def test_system_only_resolution_ignores_owner_course_and_stray_rows(db_session: Session) -> None:
    user = _user(db_session, "scope")
    other = _user(db_session, "scope-other")
    profile = _profile(db_session, user)
    course = Course(profile_id=profile.id, title="Scope course")
    db_session.add(course)
    db_session.flush()

    sys_p = _provider(db_session)
    usr_p = _provider(db_session, scope="user", user_id=user.id)
    other_p = _provider(db_session, scope="user", user_id=other.id)
    sys_task = _model(db_session, sys_p, "system-task")
    sys_fallback = _model(db_session, sys_p, "system-fallback")
    sys_default = _model(db_session, sys_p, "system-default")
    sys_embedding = _model(db_session, sys_p, "system-embedding", caps=["embeddings"])
    user_model = _model(db_session, usr_p, "user-model")
    other_model = _model(db_session, other_p, "other-model")

    db_session.add(
        TaskAssignment(
            task=MCP_TOOL_CALL_TASK,
            model_id=sys_task.id,
            fallback_model_id=sys_fallback.id,
        )
    )
    db_session.add(DefaultTaskAssignment(requires="text", model_id=sys_default.id))
    db_session.add(DefaultTaskAssignment(requires="embeddings", model_id=sys_embedding.id))
    db_session.add(
        UserTaskAssignment(
            user_id=user.id,
            task=MCP_TOOL_CALL_TASK,
            model_id=user_model.id,
            fallback_model_id=user_model.id,
        )
    )
    db_session.add(
        CourseTaskAssignment(
            course_id=course.id,
            task=MCP_TOOL_CALL_TASK,
            model_id=user_model.id,
            fallback_model_id=user_model.id,
        )
    )
    db_session.flush()

    resolved = resolve_task_models(
        db_session,
        MCP_TOOL_CALL_TASK,
        owner_user_id=user.id,
        course_id=course.id,
    )
    assert resolved.system_only is True
    assert resolved.owner_user_id is None
    assert resolved.course_id is None
    assert (resolved.primary.model_id, resolved.primary.source) == (sys_task.id, SYSTEM_TASK)
    assert (resolved.fallback.model_id, resolved.fallback.source) == (
        sys_fallback.id,
        SYSTEM_TASK,
    )
    assert user_model.id not in resolved.model_ids

    # embeddings keeps exactly the same system-only behavior; a mismatched
    # owner/course pair is ignored instead of raising because no personal
    # layer is consulted at all.
    embeddings = resolve_task_models(
        db_session,
        "embeddings",
        owner_user_id=other.id,
        course_id=course.id,
    )
    assert embeddings.system_only is True
    assert embeddings.owner_user_id is None
    assert embeddings.course_id is None
    assert embeddings.primary.model_id == sys_embedding.id
    assert other_model.id not in embeddings.model_ids

    # Every personal/course assignment helper rejects system-only tasks.
    with pytest.raises(ProviderError):
        assign_user_task(db_session, user.id, MCP_TOOL_CALL_TASK, user_model.id, None)
    with pytest.raises(ProviderError):
        assign_user_default_task(db_session, user.id, "embeddings", sys_embedding.id)
    with pytest.raises(ProviderError):
        assign_course_task(db_session, course.id, MCP_TOOL_CALL_TASK, user_model.id, None)
    with pytest.raises(ProviderError):
        assign_course_default_task(db_session, course.id, "embeddings", sys_embedding.id)


def test_user_overridable_precedence_is_unchanged(db_session: Session) -> None:
    user = _user(db_session, "precedence")
    profile = _profile(db_session, user)
    course = Course(profile_id=profile.id, title="Precedence")
    db_session.add(course)
    db_session.flush()
    sys_p = _provider(db_session)
    usr_p = _provider(db_session, scope="user", user_id=user.id)
    s_default = _model(db_session, sys_p, "s-default")
    s_task = _model(db_session, sys_p, "s-task")
    u_default = _model(db_session, usr_p, "u-default")
    u_task = _model(db_session, usr_p, "u-task")
    c_default = _model(db_session, usr_p, "c-default")
    c_task = _model(db_session, usr_p, "c-task")
    db_session.add(DefaultTaskAssignment(requires="text", model_id=s_default.id))
    db_session.flush()
    assert resolve_task_models(db_session, "chat", owner_user_id=user.id).primary.source == (
        SYSTEM_DEFAULT
    )

    db_session.add(TaskAssignment(task="chat", model_id=s_task.id))
    db_session.flush()
    assert resolve_task_models(db_session, "chat", owner_user_id=user.id).primary.source == (
        SYSTEM_TASK
    )

    db_session.add(
        UserDefaultTaskAssignment(user_id=user.id, requires="text", model_id=u_default.id)
    )
    db_session.flush()
    assert resolve_task_models(db_session, "chat", owner_user_id=user.id).primary.source == (
        USER_DEFAULT
    )

    db_session.add(UserTaskAssignment(user_id=user.id, task="chat", model_id=u_task.id))
    db_session.flush()
    assert resolve_task_models(db_session, "chat", owner_user_id=user.id).primary.source == (
        USER_TASK
    )

    from app.domain.models import CourseDefaultTaskAssignment

    db_session.add(
        CourseDefaultTaskAssignment(course_id=course.id, requires="text", model_id=c_default.id)
    )
    db_session.flush()
    assert resolve_task_models(db_session, "chat", course_id=course.id).primary.source == (
        "course_default"
    )

    db_session.add(CourseTaskAssignment(course_id=course.id, task="chat", model_id=c_task.id))
    db_session.flush()
    assert resolve_task_models(db_session, "chat", course_id=course.id).primary.source == (
        COURSE_TASK
    )


def test_mcp_tool_call_audits_the_registered_ledger_task(db_session: Session) -> None:
    audit_mcp_invocation(
        db_session,
        tool_ref="mcp.coursehub.search_courses",
        latency_ms=12,
        ok=True,
    )
    row = db_session.scalars(
        select(AiInteraction).where(AiInteraction.task == MCP_TOOL_CALL_TASK)
    ).one()
    assert row.context_type == "mcp"
    assert row.model == "mcp.coursehub.search_courses"
    assert TASKS_BY_NAME[MCP_TOOL_CALL_TASK].scope_policy is TaskScopePolicy.SYSTEM_ONLY


def test_personal_and_course_surfaces_omit_and_reject_system_only_tasks(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    text = create_system_model(client, "sys-chat", ["text"])
    embedding = create_system_model(client, "sys-embedding", ["embeddings"])
    assert (
        client.put(
            "/api/v1/tasks/defaults/text", json={"model_id": text["model"]["id"]}
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/tasks/defaults/embeddings",
            json={"model_id": embedding["model"]["id"]},
        ).status_code
        == 200
    )
    admin_tasks = {row["task"] for row in client.get("/api/v1/tasks").json()}
    assert admin_tasks >= SYSTEM_ONLY_TASKS
    admin_defaults = {row["requires"] for row in client.get("/api/v1/tasks/defaults").json()}
    assert "embeddings" in admin_defaults

    owner = plain_client(app, "task-scope-owner@study.local")
    setup = owner.post("/api/v1/me/ai/providers/openai/setup", json={"api_key": "sk-owner-key"})
    assert setup.status_code == 200, setup.text
    personal_provider = setup.json()["provider"]["id"]

    tasks = owner.get("/api/v1/me/ai/tasks")
    assert tasks.status_code == 200, tasks.text
    task_names = {row["task"] for row in tasks.json()}
    assert task_names == USER_OVERRIDABLE_TASKS
    assert task_names.isdisjoint(SYSTEM_ONLY_TASKS)

    defaults = owner.get("/api/v1/me/ai/tasks/defaults")
    assert defaults.status_code == 200, defaults.text
    requires_names = {row["requires"] for row in defaults.json()}
    assert "embeddings" not in requires_names
    assert {"text", "decision", *DECISION_SLOTS} <= requires_names

    for task in SYSTEM_ONLY_TASKS:
        rejected = owner.put(
            f"/api/v1/me/ai/tasks/{task}",
            json={"model_id": text["model"]["id"]},
        )
        assert rejected.status_code == 422, (task, rejected.text)
        default_rejected = owner.put(
            f"/api/v1/me/ai/tasks/defaults/{task}",
            json={"model_id": text["model"]["id"]},
        )
        if task == "embeddings":
            assert default_rejected.status_code == 422, default_rejected.text
        set_default = owner.put(
            f"/api/v1/me/ai/providers/{personal_provider}/set-default",
            json={"model_name": "gpt-6.1-sol", "task": task},
        )
        assert set_default.status_code == 422, (task, set_default.text)

    course = owner.post("/api/v1/courses", json={"title": "Task scope course"})
    assert course.status_code == 201, course.text
    course_id = course.json()["id"]
    listed = owner.get(f"/api/v1/courses/{course_id}/tasks")
    assert listed.status_code == 200, listed.text
    listed_names = {row["task"] for row in listed.json()}
    assert listed_names == USER_OVERRIDABLE_TASKS
    assert listed_names.isdisjoint(SYSTEM_ONLY_TASKS)
    listed_defaults = owner.get(f"/api/v1/courses/{course_id}/tasks/defaults")
    assert listed_defaults.status_code == 200, listed_defaults.text
    assert "embeddings" not in {row["requires"] for row in listed_defaults.json()}
    assert (
        owner.put(
            f"/api/v1/courses/{course_id}/tasks/embeddings",
            json={"model_id": text["model"]["id"]},
        ).status_code
        == 422
    )
    assert (
        owner.put(
            f"/api/v1/courses/{course_id}/tasks/{MCP_TOOL_CALL_TASK}",
            json={"model_id": text["model"]["id"]},
        ).status_code
        == 422
    )
    assert (
        owner.put(
            f"/api/v1/courses/{course_id}/tasks/defaults/embeddings",
            json={"model_id": embedding["model"]["id"]},
        ).status_code
        == 422
    )
