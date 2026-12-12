"""Persona authorization matrix: admin gate, hidden-404, IDOR, no escalation."""

from __future__ import annotations

from conftest import mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import enable_personas


def enable(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def non_admin(client: TestClient, email: str = "non-admin@study.local") -> TestClient:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    return TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def body(name: str = "Scoped") -> dict[str, object]:
    return {"name": name, "prompt_template": "overlay"}


def test_non_admin_admin_route_403(client: TestClient) -> None:
    enable(client)
    peer = non_admin(client)
    assert peer.get("/api/v1/admin/personas").status_code == 403
    assert peer.post("/api/v1/admin/personas", json=body()).status_code == 403
    assert peer.put("/api/v1/admin/persona-defaults/lock", json={"locked": True}).status_code == 403


def test_client_cannot_supply_scope_or_owner(client: TestClient) -> None:
    enable(client)
    for payload in (
        {"scope": "system"},
        {"user_id": "someone-else"},
        {"scope_ref": "another-profile"},
    ):
        response = client.post("/api/v1/personas", json={**body(), **payload})
        assert response.status_code == 422, response.text


def test_foreign_profile_idor_is_hidden_404(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json=body()).json()
    peer = non_admin(client)
    for response in (
        peer.get(f"/api/v1/personas/{created['id']}"),
        peer.get(f"/api/v1/personas/{created['id']}/tools"),
        peer.get(f"/api/v1/personas/{created['id']}/locales"),
        peer.get(f"/api/v1/personas/{created['id']}/skills"),
        peer.patch(f"/api/v1/personas/{created['id']}", json={"name": "x"}),
        peer.delete(f"/api/v1/personas/{created['id']}"),
        peer.post(f"/api/v1/personas/{created['id']}/preview", json={"sample": {}}),
    ):
        assert response.status_code == 404, response.text


def test_admin_cannot_read_a_private_row(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json=body()).json()
    assert client.get(f"/api/v1/admin/personas/{created['id']}").status_code == 404
    assert (
        client.patch(f"/api/v1/admin/personas/{created['id']}", json={"name": "hijack"}).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/admin/personas/{created['id']}/publish",
            json={
                "change_note": "x",
                "confirm_diff_hash": "y",
            },
        ).status_code
        == 404
    )
    assert client.post(f"/api/v1/admin/personas/{created['id']}/draft").status_code == 404


def test_non_admin_cannot_read_system_drafts(client: TestClient) -> None:
    enable(client)
    draft = client.post(
        "/api/v1/admin/personas",
        json={"name": "Hidden draft", "prompt_template": "draft", "status": "draft"},
    )
    assert draft.status_code == 201, draft.text
    peer = non_admin(client)
    assert peer.get(f"/api/v1/personas/{draft.json()['id']}").status_code == 404
    assert draft.json()["id"] not in {row["id"] for row in peer.get("/api/v1/personas").json()}


def test_published_system_never_leaks_an_admin_draft(client: TestClient) -> None:
    enable(client)
    created = client.post(
        "/api/v1/admin/personas",
        json={
            "name": "Draft-safe",
            "prompt_template": "published v1",
            "status": "published",  # ignored: creation is always draft
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "draft"
    persona_id = created.json()["id"]

    diff = client.get(f"/api/v1/admin/personas/{persona_id}/versions/1/diff").json()
    published = client.post(
        f"/api/v1/admin/personas/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert published.status_code == 200, published.text
    patched = client.patch(
        f"/api/v1/admin/personas/{persona_id}",
        json={"prompt_template": "SECRET draft v2"},
    )
    assert patched.status_code == 200, patched.text

    peer = non_admin(client)
    listed = {row["id"]: row for row in peer.get("/api/v1/personas").json()}
    assert persona_id in listed
    assert listed[persona_id]["latest_version"]["version"] == 1
    assert "SECRET" not in str(listed[persona_id])
    detail = peer.get(f"/api/v1/personas/{persona_id}")
    assert detail.status_code == 200, detail.text
    assert [row["version"] for row in detail.json()["versions"]] == [1]
    assert "SECRET" not in detail.text
    preview = peer.post(f"/api/v1/personas/{persona_id}/preview", json={"sample": {}})
    assert preview.status_code == 200, preview.text
    assert "SECRET" not in preview.text
    bootstrap = peer.get("/api/v1/personas/bootstrap").json()
    boot_row = next(row for row in bootstrap["personas"] if row["id"] == persona_id)
    assert boot_row["latest_version"]["version"] == 1
    assert "SECRET" not in str(boot_row)


def test_copyable_false_duplicate_is_403(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json={**body("No copy"), "copyable": False})
    assert created.status_code == 201
    denied = client.post(f"/api/v1/personas/{created.json()['id']}/duplicate", json={})
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "not_copyable"
