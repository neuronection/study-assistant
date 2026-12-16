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

from typing import Any, cast

import pytest
from conftest import AnonymousTestClient, grant_step_up, mint_session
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


def _fresh_admin_without_proof(app: FastAPI, email: str) -> AnonymousTestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=True, family=True)
    client = AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )
    setattr(client, "session_cookie", cookie)  # noqa: B010
    return client


def _csrf_header(token: str) -> dict[str, str]:
    return {"X-CSRF-Token": token}


def _setup_proof_admin(raw_client: TestClient) -> TestClient:
    admin = _admin(raw_client)
    _enable_personas(admin)
    issued = _proof(admin, "persona_admin")
    assert issued.status_code == 200, issued.text
    return admin


def _create_published(admin: TestClient, name: str) -> dict[str, Any]:
    created = admin.post(
        "/api/v1/admin/personas",
        json={"name": name, "prompt_template": "v1"},
        headers=_csrf(admin),
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    diff = admin.get(f"/api/v1/admin/personas/{persona_id}/versions/1/diff").json()
    published = admin.post(
        f"/api/v1/admin/personas/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
        headers=_csrf(admin),
    )
    assert published.status_code == 200, published.text
    return cast(dict[str, Any], created.json())


def _assert_persona_admin_denied(
    app: FastAPI,
    method: str,
    path: str,
    body: dict[str, object] | list[dict[str, str]] | None,
    name: str,
) -> None:
    fresh = _fresh_admin_without_proof(app, f"noproof-{name}@study.local")
    csrf = fresh.headers.get("X-CSRF-Token")
    assert csrf
    kwargs: dict[str, Any] = {"headers": _csrf_header(str(csrf))}
    if body is not None:
        kwargs["json"] = body
    denied = getattr(fresh, method)(path, **kwargs)
    assert denied.status_code == 403, (method, path, denied.text)
    assert denied.json()["detail"] == {
        "code": "step_up_required",
        "action": "persona_admin",
    }


def test_every_persona_admin_mutation_requires_step_up(raw_client: TestClient) -> None:
    app = raw_client.app
    assert isinstance(app, FastAPI)
    admin = _setup_proof_admin(raw_client)
    base = "/api/v1/admin/personas"

    persona = _create_published(admin, "All actions")
    pid = persona["id"]
    # draft for discard/move/preview paths
    draft_patch = admin.patch(
        f"{base}/{pid}",
        json={"prompt_template": "draft"},
        headers=_csrf(admin),
    )
    assert draft_patch.status_code == 200, draft_patch.text
    draft = admin.get(f"{base}/{pid}").json()
    diff = admin.get(f"{base}/{pid}/versions/2/diff").json()

    checks: list[tuple[str, str, dict[str, object] | list[dict[str, str]] | None, str]] = [
        ("patch", f"{base}/{pid}", {"description": "n"}, "patch"),
        ("post", f"{base}/{pid}/duplicate", {"name": "Copy"}, "duplicate"),
        ("post", f"{base}/{pid}/archive", None, "archive"),
        ("post", f"{base}/{pid}/draft", None, "move-draft"),
        ("post", f"{base}/{pid}/draft/discard", None, "discard"),
        ("post", f"{base}/{pid}/versions/1/restore", None, "restore"),
        ("put", f"{base}/{pid}/locales", [{"locale": "de", "name": "De"}], "locales"),
        (
            "post",
            f"{base}/{pid}/publish",
            {"change_note": "n", "confirm_diff_hash": diff["diff_hash"]},
            "publish",
        ),
        (
            "put",
            "/api/v1/admin/personas/default?scope=system",
            {"persona_id": pid},
            "default",
        ),
        ("put", "/api/v1/admin/personas/default/lock", {"locked": True}, "lock"),
        (
            "post",
            f"{base}/localize",
            {
                "source_locale": "en",
                "source": {
                    "name": "Persona",
                    "description": "Description",
                    "language_notes": "",
                },
                "target_locales": ["de"],
            },
            "localize",
        ),
        ("delete", f"{base}/{pid}", None, "delete"),
    ]
    for method, path, body, name in checks:
        _assert_persona_admin_denied(app, method, path, body, name)

    # State is unchanged after every denial (draft revision still 1).
    after = admin.get(f"{base}/{pid}").json()
    assert after["draft"]["revision"] == draft["draft"]["revision"]

    # Locale review needs a draft locale with a valid source hash.
    admin.put(
        f"{base}/{pid}/locales",
        json=[{"locale": "de", "name": "De", "description": "Text"}],
        headers=_csrf(admin),
    )
    _assert_persona_admin_denied(
        app, "post", f"{base}/{pid}/locales/de/review", None, "locale-review"
    )

    # Admin preview is a read and stays available without step-up.
    fresh = _fresh_admin_without_proof(app, "preview-read@study.local")
    fresh_csrf = str(fresh.headers.get("X-CSRF-Token") or "")
    preview = fresh.post(
        f"{base}/{pid}/preview",
        json={"sample": {}},
        headers=_csrf_header(fresh_csrf),
    )
    assert preview.status_code == 200, preview.text

    # With a fresh proof the mutation succeeds.
    grant_step_up(app, str(cast(Any, fresh).session_cookie), ("persona_admin",))
    archived = fresh.post(f"{base}/{pid}/archive", headers=_csrf_header(fresh_csrf))
    assert archived.status_code == 200, archived.text
