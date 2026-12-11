"""Non-admin onboarding state (plan 88a §4.2a/§4.3).

The wizard's provider/model/default steps mutate instance AI config. A
non-admin with no provider still reads a usable onboarding state (so the
UI can show "ask your administrator") but cannot perform the setup writes.
"""

from __future__ import annotations

from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient


def plain_client(app: FastAPI) -> TestClient:
    cookie, csrf, profile = mint_session(app, email="onboard-plain@study.local", is_admin=False)
    return AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def test_non_admin_reads_onboarding_state_without_provider(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    plain = plain_client(app)
    state = plain.get("/api/v1/onboarding/state")
    assert state.status_code == 200, state.text
    body = state.json()
    assert body["has_provider"] is False
    assert body["has_course"] is False


def test_non_admin_cannot_run_provider_or_default_steps(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    plain = plain_client(app)
    assert (
        plain.post("/api/v1/providers/openai/setup", json={"api_key": "sk-test"}).status_code
        == 403
    )
    assert plain.get("/api/v1/providers/detect-local").status_code == 403
    # model discovery reads stored keys and outbound requests
    assert plain.get("/api/v1/providers/missing/remote-models").status_code == 403
    assert plain.put("/api/v1/tasks/defaults/text", json={"model_id": None}).status_code == 403


def test_first_admin_can_run_setup_steps(client: TestClient) -> None:
    presets = client.get("/api/v1/providers/presets")
    assert presets.status_code == 200
    defaults = client.get("/api/v1/tasks/defaults")
    assert defaults.status_code == 200
