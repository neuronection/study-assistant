"""`GET/PATCH /api/v1/me/profile` behaviour (plan 85).

Proves auth, the writable-field whitelist, validation, omission semantics,
atomic link replacement, CSRF, the missing-table fallback, and that the route
is user-scoped: no header, the caller's own header, and a foreign
`X-Profile-Id` all return the caller's own envelope.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from conftest import mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.auth.stores import StudyUserStore
from app.domain.models import UserProfile

SECOND_EMAIL = "second-profile@study.local"


def _profile(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/v1/me/profile")
    assert response.status_code == 200, response.text
    document: dict[str, Any] = response.json()
    return document


def _saved_header(client: TestClient, name: str) -> str | None:
    return client.headers.get(name)


def _restore_header(client: TestClient, name: str, value: str | None) -> None:
    if value is None:
        client.headers.pop(name, None)
    else:
        client.headers[name] = value


def test_unauthenticated_get_is_401(raw_client: TestClient) -> None:
    response = raw_client.get("/api/v1/me/profile")
    assert response.status_code == 401, response.text


def test_cache_control_is_private_no_store(client: TestClient) -> None:
    response = client.get("/api/v1/me/profile")
    assert response.headers["cache-control"] == "private, no-store"


def test_patch_writes_only_the_whitelisted_fields(client: TestClient) -> None:
    before = _profile(client)
    response = client.patch(
        "/api/v1/me/profile",
        json={
            "displayName": "  Alex  ",
            "bio": "Second-year computer science student.",
            "timezone": "Europe/Athens",
            "links": [
                {"kind": "github", "url": "https://github.com/alex", "label": "GitHub"},
                {"kind": "website", "url": "https://alex.example", "label": ""},
            ],
        },
    )
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["displayName"] == "Alex"
    assert document["bio"] == "Second-year computer science student."
    assert document["timezone"] == "Europe/Athens"
    assert document["links"] == [
        {"kind": "github", "url": "https://github.com/alex", "label": "GitHub"},
        {"kind": "website", "url": "https://alex.example", "label": ""},
    ]
    assert document["details"] == {"schemaVersion": 1, "product": "study"}
    assert document["updatedAt"] != before["updatedAt"]
    assert datetime.fromisoformat(document["updatedAt"].replace("Z", "+00:00")).tzinfo

    assert _profile(client) == document


def test_read_only_and_unknown_fields_return_422(client: TestClient) -> None:
    cases: list[dict[str, Any]] = [
        {"userId": "0f2b9f4e-5b7a-4f2e-9b7a-4c1d2e3f4a5b"},
        {"email": "other@example.com"},
        {"fullName": "Alex Doe"},
        {"avatarUrl": None},
        {"details": {"schemaVersion": 1, "product": "study"}},
        {"schemaVersion": 2},
        {"updatedAt": "2026-12-08T12:00:00Z"},
        {"unknownField": "x"},
    ]
    for payload in cases:
        response = client.patch("/api/v1/me/profile", json=payload)
        assert response.status_code == 422, (payload, response.text)


def test_invalid_values_return_422(client: TestClient) -> None:
    cases: list[dict[str, Any]] = [
        {"timezone": "Mars/Olympus"},
        {"timezone": "UTC+03:00"},
        {"links": [{"kind": "github", "url": "ftp://github.com/alex", "label": ""}]},
        {"links": [{"kind": "github", "url": "not-a-url", "label": ""}]},
        {"links": [{"kind": "myspace", "url": "https://example.com", "label": ""}]},
        {"links": [{"kind": "other", "url": "https://example.com", "label": ""}] * 9},
        {"links": None},
        {"displayName": "x" * 161},
        {"bio": "x" * 2001},
    ]
    for payload in cases:
        response = client.patch("/api/v1/me/profile", json=payload)
        assert response.status_code == 422, (payload, response.text)


def test_omitted_fields_stay_and_null_clears(client: TestClient) -> None:
    client.patch(
        "/api/v1/me/profile",
        json={
            "displayName": "Override",
            "bio": "Keep me",
            "timezone": "Europe/Athens",
            "links": [{"kind": "github", "url": "https://github.com/a", "label": ""}],
        },
    )
    after_bio = client.patch("/api/v1/me/profile", json={"bio": "New bio"}).json()
    assert after_bio["bio"] == "New bio"
    assert after_bio["displayName"] == "Override"
    assert after_bio["timezone"] == "Europe/Athens"
    assert len(after_bio["links"]) == 1

    cleared = client.patch(
        "/api/v1/me/profile",
        json={"displayName": None, "bio": None, "timezone": None, "links": []},
    ).json()
    assert cleared["displayName"] == "session"  # fallback to the email local part
    assert cleared["bio"] == ""
    assert cleared["timezone"] is None
    assert cleared["links"] == []


def test_links_replacement_is_atomic(client: TestClient) -> None:
    first = client.patch(
        "/api/v1/me/profile",
        json={
            "links": [
                {"kind": "github", "url": "https://github.com/a", "label": "a"},
                {"kind": "website", "url": "https://a.example", "label": "b"},
            ]
        },
    ).json()
    assert len(first["links"]) == 2

    second = client.patch(
        "/api/v1/me/profile",
        json={"links": [{"kind": "other", "url": "https://only.example", "label": ""}]},
    ).json()
    assert second["links"] == [{"kind": "other", "url": "https://only.example", "label": ""}]


def test_csrf_is_required_for_cookie_patch(client: TestClient) -> None:
    token = _saved_header(client, "X-CSRF-Token")
    client.headers.pop("X-CSRF-Token", None)
    try:
        response = client.patch("/api/v1/me/profile", json={"bio": "no csrf"})
    finally:
        _restore_header(client, "X-CSRF-Token", token)
    assert response.status_code == 403, response.text


def test_header_matrix_returns_the_callers_own_envelope(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    _cookie, _csrf, foreign_profile = mint_session(app, email=SECOND_EMAIL)
    own = _profile(client)

    # No header at all.
    own_header = _saved_header(client, "X-Profile-Id")
    client.headers.pop("X-Profile-Id", None)
    try:
        assert _profile(client)["userId"] == own["userId"]
    finally:
        _restore_header(client, "X-Profile-Id", own_header)

    # The caller's own profile header.
    assert _profile(client)["userId"] == own["userId"]

    # A foreign user's header must be ignored, not trusted or 403'd.
    client.headers["X-Profile-Id"] = foreign_profile
    try:
        assert _profile(client)["userId"] == own["userId"]
    finally:
        _restore_header(client, "X-Profile-Id", own_header)


def test_patch_writes_only_the_callers_row(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    users = StudyUserStore(app.state.session_factory)
    other = users.create(email="other-row@study.local", password_hash=None)
    with app.state.session_factory() as session:
        other_profile = session.get(UserProfile, other.id)
        assert other_profile is not None
        other_profile.display_name = "Other"
        session.commit()

    client.patch("/api/v1/me/profile", json={"displayName": "Mine"})

    with app.state.session_factory() as session:
        refreshed = session.get(UserProfile, other.id)
        assert refreshed is not None
        assert refreshed.display_name == "Other"


def test_missing_table_read_fallback_and_registration(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    with factory() as session:
        session.execute(text("DROP TABLE user_profile_links"))
        session.execute(text("DROP TABLE user_profiles"))
        session.commit()

    response = client.get("/api/v1/me/profile")
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["details"] == {"schemaVersion": 1, "product": "study"}
    assert document["links"] == []

    user = StudyUserStore(factory).create(
        email="post-migration@study.local", password_hash=None
    )
    assert user.id
