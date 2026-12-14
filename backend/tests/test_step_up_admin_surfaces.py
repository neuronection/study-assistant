"""Step-up enforcement on study's two remaining configuration surfaces.

The auth-kit owns the closed action set and the enforcement point; study
maps its own admin route manifest:

* `ai.tasks` (AI providers/models/task assignments/settings/preset setup/
  set-default) -> `StepUpAction.AI_CONFIG`
* `tools.personas` (instance persona lifecycle/default/lock) ->
  `StepUpAction.PERSONA_ADMIN`

A proof is fresh re-authentication bound to one session family and one
action, so it can never authorize the other surface. The route's ordinary
authorization/404 resolution runs first: a non-admin sees the normal
refusal, never a challenge.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import enable_personas
from sqlalchemy import select

from app.domain.models import AiPersona, Provider
from app.services.platform.profiles import get_or_create_default

PASSWORD = "stepup-password-1"
ADMIN_EMAIL = "stepup-surfaces-admin@study.local"


def _csrf(raw_client: TestClient) -> dict[str, str]:
    token = raw_client.cookies.get("sa_csrf")
    assert token
    return {"X-CSRF-Token": token}


def _register(raw_client: TestClient, email: str, password: str = PASSWORD) -> str:
    created = raw_client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _proof(raw_client: TestClient, action: str) -> Any:
    return raw_client.post(
        "/api/v1/auth/step-up",
        json={"action": action, "password": PASSWORD},
        headers=_csrf(raw_client),
    )


def _admin(raw_client: TestClient) -> TestClient:
    user_id = _register(raw_client, ADMIN_EMAIL)
    app = raw_client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        profile_id = str(get_or_create_default(session, user_id).id)
    raw_client.headers["X-Profile-Id"] = profile_id
    return raw_client


def _enable_personas(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def _provider_body() -> dict[str, object]:
    return {
        "name": "Step-up provider",
        "type": "openai_compatible",
        "base_url": "https://example.test/v1",
    }


def _persona_body() -> dict[str, object]:
    return {"name": "Step-up persona", "prompt_template": "Hello."}


def _provider_count(client: TestClient) -> int:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        return len(session.scalars(select(Provider)).all())


def _system_persona_count(client: TestClient) -> int:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        return len(session.scalars(select(AiPersona).where(AiPersona.scope == "system")).all())


def test_ai_config_system_write_requires_proof_and_leaves_no_row(
    raw_client: TestClient,
) -> None:
    admin = _admin(raw_client)

    denied = admin.post("/api/v1/ai/providers", json=_provider_body(), headers=_csrf(admin))
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {"code": "step_up_required", "action": "ai_config"}
    assert _provider_count(admin) == 0

    issued = _proof(admin, "ai_config")
    assert issued.status_code == 200, issued.text
    assert issued.json()["action"] == "ai_config"

    allowed = admin.post("/api/v1/ai/providers", json=_provider_body(), headers=_csrf(admin))
    assert allowed.status_code == 201, allowed.text
    assert _provider_count(admin) == 1


def test_persona_admin_mutation_requires_its_own_proof(raw_client: TestClient) -> None:
    admin = _admin(raw_client)
    _enable_personas(admin)
    before = _system_persona_count(admin)

    denied = admin.post("/api/v1/admin/personas", json=_persona_body(), headers=_csrf(admin))
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {"code": "step_up_required", "action": "persona_admin"}
    assert _system_persona_count(admin) == before

    issued = _proof(admin, "persona_admin")
    assert issued.status_code == 200, issued.text
    assert issued.json()["action"] == "persona_admin"

    allowed = admin.post("/api/v1/admin/personas", json=_persona_body(), headers=_csrf(admin))
    assert allowed.status_code == 201, allowed.text
    assert _system_persona_count(admin) == before + 1


def test_ai_config_proof_does_not_authorize_persona_admin(raw_client: TestClient) -> None:
    admin = _admin(raw_client)
    _enable_personas(admin)
    assert _proof(admin, "ai_config").status_code == 200

    denied = admin.post("/api/v1/admin/personas", json=_persona_body(), headers=_csrf(admin))
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {"code": "step_up_required", "action": "persona_admin"}


def test_persona_admin_proof_does_not_authorize_ai_config(raw_client: TestClient) -> None:
    admin = _admin(raw_client)
    assert _proof(admin, "persona_admin").status_code == 200

    denied = admin.post("/api/v1/ai/providers", json=_provider_body(), headers=_csrf(admin))
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == {"code": "step_up_required", "action": "ai_config"}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/api/v1/ai/providers", _provider_body()),
        ("put", "/api/v1/ai/tasks/chat", {"model_id": None}),
        ("post", "/api/v1/admin/personas", _persona_body()),
        ("put", "/api/v1/admin/personas/default/lock", {"locked": True}),
    ],
)
def test_non_admin_refusal_precedes_step_up_challenge(
    raw_client: TestClient, method: str, path: str, body: dict[str, object]
) -> None:
    _admin(raw_client)
    app = raw_client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(app, email=f"plain-{method}@study.local", is_admin=False)
    plain = AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )

    response = getattr(plain, method)(path, json=body, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "admin access required"
