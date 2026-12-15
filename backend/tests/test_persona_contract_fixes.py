"""Study persona correctness/hardening regressions (plans 244 §B and 246 §1)."""

from __future__ import annotations

import base64
import io
import json
from typing import Any
from uuid import uuid4

import pytest
from conftest import mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import (
    create_persona,
    create_user_profile,
    enable_personas,
)
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.vocab import ContentLocaleStatus
from app.domain.models import (
    AiPersona,
    AiPersonaDefault,
    AiPersonaDraft,
    AiPersonaLocale,
    AuditEvent,
    InstanceSetting,
    Skill,
    SkillVersion,
)
from app.services.platform.personas import (
    PERSONA_ACCENTS,
    PERSONA_ICONS,
    PersonaError,
    default_for_user,
    effective_system_default,
)


def _image(
    kind: str,
    *,
    size: tuple[int, int] = (4, 4),
    color: tuple[int, int, int] = (30, 90, 160),
) -> bytes:
    fmt = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[kind]
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def _data_url(kind: str, payload: bytes) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(payload).decode()}"


def _decode_data_url(url: str) -> bytes:
    _, _, encoded = url.partition(",")
    return base64.b64decode(encoded)


def _enable(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def _peer(client: TestClient, email: str | None = None) -> TestClient:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(
        app, email=email or f"peer-{uuid4().hex[:8]}@study.local", is_admin=False
    )
    return TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def _publish(client: TestClient, persona_id: str, api: str = "/api/v1/admin/personas") -> Any:
    diff = client.get(f"{api}/{persona_id}/versions/1/diff").json()
    return client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
    )


# ---------------------------------------------------------------------------
# Tool rules, validation codes and limits
# ---------------------------------------------------------------------------


def test_tool_rules_roundtrip_all_contract_modes_and_reject_ask(client: TestClient) -> None:
    _enable(client)
    created = client.post(
        "/api/v1/personas",
        json={
            "name": "Rule roundtrip",
            "prompt_template": "Hello",
            "tools": [
                {"tool_key": "CALC", "mode": "inherit"},
                {"tool_key": "READ", "mode": "allow"},
                {"tool_key": "QUIZ", "mode": "deny"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    rules = {row["tool_key"]: row["mode"] for row in created.json()["tools"]}
    assert rules == {"CALC": "inherit", "READ": "allow", "QUIZ": "deny"}
    assert all("ask" not in str(row).lower() for row in created.json()["tools"])

    patched = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"tools": [{"tool_key": "QUIZ", "mode": "deny"}]},
    )
    assert patched.status_code == 200, patched.text
    listed = client.get(f"/api/v1/personas/{persona_id}/tools").json()
    assert [(row["tool_key"], row["mode"]) for row in listed] == [("QUIZ", "deny")]

    invalid = client.post(
        "/api/v1/personas",
        json={
            "name": "Ask drift",
            "prompt_template": "Hello",
            "tools": [{"tool_key": "CALC", "mode": "ask"}],
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "tool_rule_invalid"


def test_whitespace_name_is_typed_name_invalid_and_key_is_deterministic(client: TestClient) -> None:
    _enable(client)
    for index, name in enumerate(("   ", "\t\n")):
        response = client.post(
            "/api/v1/personas",
            json={"name": name, "prompt_template": "Hi"},
        )
        assert response.status_code == 422, (index, response.text)
        assert response.json()["detail"]["code"] == "name_invalid"

    slug_body = {"name": "Deterministic Slug", "prompt_template": "Hi"}
    first = client.post("/api/v1/personas", json=slug_body)
    assert first.status_code == 201, first.text
    assert first.json()["key"] == "deterministic-slug"
    assert client.delete(f"/api/v1/personas/{first.json()['id']}").status_code == 204
    again = client.post("/api/v1/personas", json=slug_body)
    assert again.status_code == 201, again.text
    assert again.json()["key"] == "deterministic-slug"


def test_contract_limits_and_full_icon_accent_vocabulary(client: TestClient) -> None:
    _enable(client)
    for icon in sorted(PERSONA_ICONS):
        response = client.post(
            "/api/v1/personas",
            json={"name": f"Icon {icon[:20]}", "prompt_template": "Hi", "icon": icon},
        )
        assert response.status_code == 201, (icon, response.text)
        assert response.json()["icon"] == icon
    for accent in sorted(PERSONA_ACCENTS):
        response = client.post(
            "/api/v1/personas",
            json={"name": f"Accent {accent[:20]}", "prompt_template": "Hi", "accent": accent},
        )
        assert response.status_code == 201, (accent, response.text)
        assert response.json()["accent"] == accent
    assert (
        client.post(
            "/api/v1/personas",
            json={"name": "Bad icon", "prompt_template": "Hi", "icon": "not-real"},
        ).json()["detail"]["code"]
        == "invalid_icon"
    )
    assert (
        client.post(
            "/api/v1/personas",
            json={"name": "Bad accent", "prompt_template": "Hi", "accent": "not-real"},
        ).json()["detail"]["code"]
        == "invalid_accent"
    )

    overlong = [
        {"name": "x" * 41, "prompt_template": "Hi"},
        {"name": "Desc", "description": "x" * 121, "prompt_template": "Hi"},
        {"name": "Prompt", "prompt_template": "x" * 8193},
        {
            "name": "Locale name",
            "prompt_template": "Hi",
            "locales": [{"locale": "de", "name": "x" * 41}],
        },
        {
            "name": "Locale desc",
            "prompt_template": "Hi",
            "locales": [{"locale": "de", "name": "De", "description": "x" * 121}],
        },
        {
            "name": "Locale notes",
            "prompt_template": "Hi",
            "locales": [{"locale": "de", "name": "De", "language_notes": "x" * 501}],
        },
        {
            "name": "Locale code",
            "prompt_template": "Hi",
            "locales": [{"locale": "x" * 36, "name": "De"}],
        },
        {
            "name": "Locale pattern",
            "prompt_template": "Hi",
            "locales": [{"locale": "en--US", "name": "De"}],
        },
    ]
    for index, body in enumerate(overlong):
        response = client.post("/api/v1/personas", json=body)
        assert response.status_code == 422, (index, response.text)

    created = client.post("/api/v1/personas", json={"name": "Gen", "prompt_template": "Hi"}).json()
    for bad in (
        {"max_tokens": 65537},
        {"stop": ["x" * 65]},
        {"stop": ["", "ok"]},
        {"temperature": 3},
    ):
        response = client.patch(
            f"/api/v1/personas/{created['id']}",
            json={"generation_config": bad},
        )
        assert response.status_code == 422, (bad, response.text)
        assert response.json()["detail"]["code"] == "generation_config_invalid"

    default_locale = client.patch(
        f"/api/v1/personas/{created['id']}",
        json={"default_locale": "fr-CA", "response_language": "fr-CA"},
    )
    assert default_locale.status_code == 200, default_locale.text
    assert default_locale.json()["current_version"]["default_locale"] == "fr-CA"
    assert default_locale.json()["current_version"]["response_language"] == "fr-CA"


def test_cross_scope_names_are_per_scope_and_clear_semantics(client: TestClient) -> None:
    _enable(client)
    same_as_builtin = client.post(
        "/api/v1/personas",
        json={"name": "Study tutor", "prompt_template": "Hi"},
    )
    assert same_as_builtin.status_code == 201, same_as_builtin.text
    duplicate = client.post(
        "/api/v1/personas", json={"name": " study tutor ", "prompt_template": "Hi"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "duplicate_name"

    persona = same_as_builtin.json()
    avatar = _data_url("png", _image("png"))
    set_media = client.patch(
        f"/api/v1/personas/{persona['id']}",
        json={"avatar": {"data_url": avatar}, "tags": [{"label": "One"}]},
    )
    assert set_media.status_code == 200, set_media.text
    preserved = client.patch(f"/api/v1/personas/{persona['id']}", json={"description": "kept"})
    assert preserved.json()["avatar"] == set_media.json()["avatar"]
    assert preserved.json()["tags"] == set_media.json()["tags"]
    clear_tags_null = client.patch(f"/api/v1/personas/{persona['id']}", json={"tags": None})
    assert clear_tags_null.status_code == 200, clear_tags_null.text
    assert clear_tags_null.json()["tags"] == []
    assert clear_tags_null.json()["avatar"] == set_media.json()["avatar"]
    clear_avatar = client.patch(f"/api/v1/personas/{persona['id']}", json={"avatar": None})
    assert clear_avatar.json()["avatar"] is None


# ---------------------------------------------------------------------------
# Draft identity/media, consecutive drafts, publish CAS, discard, restore
# ---------------------------------------------------------------------------


def test_admin_draft_stages_identity_media_and_is_invisible_to_users(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    avatar_v1 = _data_url("png", _image("png", size=(300, 300), color=(1, 2, 3)))
    avatar_v2 = _data_url("jpeg", _image("jpeg", size=(300, 300), color=(200, 10, 10)))
    created = client.post(
        api,
        json={
            "name": "Staged tutor",
            "description": "Published identity",
            "prompt_template": "Published prompt",
            "avatar": {"data_url": avatar_v1},
            "tags": [{"label": "Live"}],
        },
    )
    assert created.status_code == 201, created.text
    persona = created.json()
    persona_id = persona["id"]
    assert _publish(client, persona_id).status_code == 200
    published = client.get(f"{api}/{persona_id}").json()
    published_avatar = published["avatar"]
    peer = _peer(client)

    patched = client.patch(
        f"{api}/{persona_id}",
        json={
            "name": "Draft name",
            "description": "Draft identity",
            "icon": "compass",
            "accent": "success",
            "avatar": {"data_url": avatar_v2},
            "tags": [{"label": "Draft tag"}],
            "prompt_template": "Draft prompt",
        },
    )
    assert patched.status_code == 200, patched.text
    detail = patched.json()
    assert detail["name"] == "Draft name"
    assert detail["description"] == "Draft identity"
    assert detail["icon"] == "compass"
    assert detail["accent"] == "success"
    assert detail["avatar"]["data_url"].startswith("data:image/jpeg;base64,")
    assert detail["tags"] == [{"label": "Draft tag"}]
    assert detail["draft"]["revision"] == 1
    # Admin editor reloads the newest draft/working version.
    assert detail["current_version"]["prompt_template"] == "Draft prompt"
    assert detail["latest_version"]["prompt_template"] == "Draft prompt"

    listed = {row["id"]: row for row in peer.get("/api/v1/personas").json()}
    assert listed[persona_id]["name"] == "Staged tutor"
    assert listed[persona_id]["description"] == "Published identity"
    assert listed[persona_id]["avatar"]["data_url"].startswith("data:image/")
    assert listed[persona_id]["avatar"] != published_avatar
    assert listed[persona_id]["tags"] == [{"label": "Live"}]
    assert listed[persona_id]["current_version"]["prompt_template"] == "Published prompt"
    assert "Draft" not in str(listed[persona_id])
    boot = peer.get("/api/v1/personas/bootstrap").json()
    boot_row = next(row for row in boot["personas"] if row["id"] == persona_id)
    assert boot_row["name"] == "Staged tutor"
    assert boot_row["current_version"]["prompt_template"] == "Published prompt"

    # Discard reverts the admin editor to published and clears the draft row.
    discarded = client.post(f"{api}/{persona_id}/draft/discard")
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["name"] == "Staged tutor"
    assert discarded.json()["description"] == "Published identity"
    assert discarded.json()["tags"] == [{"label": "Live"}]
    assert discarded.json()["draft"] is None
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert session.scalars(select(AiPersonaDraft)).first() is None

    # A second draft lifecycle publishes identity + media atomically.
    second = client.patch(
        f"{api}/{persona_id}",
        json={"name": "Promoted tutor", "tags": [{"label": "Promoted"}]},
    )
    assert second.status_code == 200, second.text
    version = second.json()["current_version"]["version"]
    diff = client.get(f"{api}/{persona_id}/versions/{version}/diff").json()
    assert diff["identity"]["before"]["name"] == "Staged tutor"
    assert diff["identity"]["after"]["name"] == "Promoted tutor"
    published_now = client.post(
        f"{api}/{persona_id}/publish",
        json={
            "change_note": "identity only",
            "confirm_diff_hash": diff["diff_hash"],
            "expected_revision": second.json()["draft"]["revision"],
        },
    )
    assert published_now.status_code == 200, published_now.text
    admin_after = client.get(f"{api}/{persona_id}").json()
    assert admin_after["draft"] is None
    assert admin_after["name"] == "Promoted tutor"
    assert admin_after["tags"] == [{"label": "Promoted"}]
    user_after = next(row for row in peer.get("/api/v1/personas").json() if row["id"] == persona_id)
    assert user_after["name"] == "Promoted tutor"
    assert user_after["tags"] == [{"label": "Promoted"}]


def test_consecutive_admin_drafts_and_publish_current_conflict(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": "Draft chain", "prompt_template": "v1"})
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    assert _publish(client, persona_id).status_code == 200

    first = client.patch(
        f"{api}/{persona_id}",
        json={
            "prompt_template": "v2 draft",
            "generation_config": {"temperature": 0.4},
            "locales": [
                {
                    "locale": "de",
                    "name": "Entwurf",
                    "description": "Beschreibung",
                    "language_notes": "Kurz.",
                }
            ],
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["current_version"]["version"] == 2
    assert first.json()["current_version"]["prompt_template"] == "v2 draft"
    assert first.json()["draft"]["revision"] == 1

    stale_revision = client.patch(
        f"{api}/{persona_id}",
        json={"prompt_template": "stale writer", "expected_revision": 99},
    )
    assert stale_revision.status_code == 409
    assert stale_revision.json()["detail"]["code"] == "diff_changed"

    second = client.patch(
        f"{api}/{persona_id}",
        json={
            "prompt_template": "v3 draft",
            "skills": [{"skill_key": "chat.answer", "activation": "always"}],
            "locales": [
                {
                    "locale": "de",
                    "name": "Entwurf 2",
                    "description": "Beschreibung",
                    "language_notes": "Kurz.",
                }
            ],
            "expected_revision": 1,
        },
    )
    assert second.status_code == 200, second.text
    detail = second.json()
    assert detail["current_version"]["version"] == 3
    assert detail["current_version"]["prompt_template"] == "v3 draft"
    assert detail["draft"]["revision"] == 2
    assert detail["locales"][0]["name"] == "Entwurf 2"
    assert detail["skills"][0]["skill_key"] == "chat.answer"
    assert detail["current_version"]["generation_config"]["temperature"] == 0.4
    # Published locales remain the old version's (empty) set.
    versions = {row["version"]: row for row in detail["versions"]}
    assert versions[1]["is_current"] is True
    assert versions[2]["is_current"] is False
    assert detail["current_version"]["is_current"] is False
    assert detail["current_version"]["version"] == 3
    assert "Entwurf" not in json.dumps(client.get(f"/api/v1/personas/{persona_id}").json())

    diff = client.get(f"{api}/{persona_id}/versions/3/diff").json()
    assert diff["locales"]["after"][0]["name"] == "Entwurf 2"
    assert diff["default_locale"]["after"] == "en"
    stale = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "stale", "confirm_diff_hash": "bad"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "diff_changed"

    # Fresh diff hash from a stale revision is a conflict (CAS).
    wrong_revision = client.post(
        f"{api}/{persona_id}/publish",
        json={
            "change_note": "cas",
            "confirm_diff_hash": diff["diff_hash"],
            "expected_revision": 1,
        },
    )
    assert wrong_revision.status_code == 409
    assert wrong_revision.json()["detail"]["code"] == "diff_changed"

    published = client.post(
        f"{api}/{persona_id}/publish",
        json={
            "change_note": "v3",
            "confirm_diff_hash": diff["diff_hash"],
            "expected_revision": 2,
        },
    )
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 3
    assert published.json()["is_current"] is True

    # Publishing the already-current version is an idempotent no-op when the
    # confirm hash matches, and a 409 only when the hash is stale.
    current_diff = client.get(f"{api}/{persona_id}/versions/3/diff").json()
    again = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "again", "confirm_diff_hash": current_diff["diff_hash"]},
    )
    assert again.status_code == 200, again.text
    assert again.json()["version"] == 3
    stale_again = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "stale", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert stale_again.status_code == 409
    assert stale_again.json()["detail"]["code"] == "diff_changed"


def test_locale_immutability_provenance_and_review(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": "Locale immutable", "prompt_template": "v1"})
    persona_id = created.json()["id"]
    assert _publish(client, persona_id).status_code == 200
    detail_v1 = client.get(f"{api}/{persona_id}").json()
    version_1_id = detail_v1["current_version"]["id"]

    forged_source = client.patch(
        f"{api}/{persona_id}",
        json={
            "locales": [
                {
                    "locale": "fr",
                    "name": "Tuteur",
                    "source": "machine",
                }
            ]
        },
    )
    assert forged_source.status_code == 422

    patched = client.patch(
        f"{api}/{persona_id}",
        json={
            "locales": [
                {
                    "locale": "fr",
                    "name": "Tuteur",
                    "description": "Patient",
                    "language_notes": "Réponds en français.",
                }
            ]
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["locales"][0]["source"] == "authored"
    # Simulate the audited server-side translation path marking the draft row
    # machine-produced (no client write can reach this state).
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        draft_row = session.scalars(
            select(AiPersonaLocale).where(
                AiPersonaLocale.locale == "fr",
                AiPersonaLocale.status == ContentLocaleStatus.DRAFT.value,
            )
        ).first()
        assert draft_row is not None
        draft_row.source = "machine"
        session.commit()
    refreshed = client.get(f"{api}/{persona_id}").json()
    draft_locale = refreshed["locales"][0]
    assert draft_locale["source"] == "machine"
    assert draft_locale["status"] == "draft"
    assert draft_locale["source_hash"]
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert (
            session.scalars(
                select(AiPersonaLocale).where(AiPersonaLocale.version_id == version_1_id)
            ).all()
            == []
        )
    published_user_locales = client.get(f"/api/v1/personas/{persona_id}/locales").json()
    assert published_user_locales == []

    # Client cannot forge review fields.
    forged = client.put(
        f"{api}/{persona_id}/locales",
        json=[
            {
                "locale": "fr",
                "name": "Tuteur",
                "reviewed_by": "00000000-0000-0000-0000-000000000000",
                "reviewed_at": "2026-12-15T00:00:00Z",
            }
        ],
    )
    assert forged.status_code == 422

    reviewed = client.post(f"{api}/{persona_id}/locales/fr/review")
    assert reviewed.status_code == 200, reviewed.text
    reviewed_body = reviewed.json()
    assert reviewed_body["reviewed_by"] is not None
    assert reviewed_body["reviewed_at"] is not None
    assert reviewed_body["revision"] == 2
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        rows = list(
            session.scalars(
                select(AiPersonaLocale)
                .where(AiPersonaLocale.locale == "fr")
                .order_by(AiPersonaLocale.revision)
            )
        )
        assert [row.revision for row in rows] == [1, 2]
        assert rows[0].reviewed_at is None
        assert rows[1].reviewed_at is not None

    # Publishing promotes the draft locale row; the old version row is untouched.
    patched_version = refreshed["current_version"]["version"]
    diff = client.get(f"{api}/{persona_id}/versions/{patched_version}/diff").json()
    published = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "fr", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert published.status_code == 200, published.text
    user_locales = client.get(f"/api/v1/personas/{persona_id}/locales").json()
    assert user_locales[0]["source"] == "machine"
    assert user_locales[0]["reviewed_by"] is not None
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        old_rows = session.scalars(
            select(AiPersonaLocale).where(AiPersonaLocale.version_id == version_1_id)
        ).all()
        assert old_rows == []

    # Editing the locale content clears the carried review and creates a new
    # draft version; the published locale row stays unchanged until publish.
    edited = client.patch(
        f"{api}/{persona_id}",
        json={
            "locales": [
                {
                    "locale": "fr",
                    "name": "Tuteur édité",
                    "description": "Patient",
                    "language_notes": "Réponds en français.",
                }
            ]
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["locales"][0]["source"] == "authored"
    assert edited.json()["locales"][0]["reviewed_by"] is None
    assert edited.json()["locales"][0]["revision"] == 1
    still_published = client.get(f"/api/v1/personas/{persona_id}/locales").json()
    assert still_published[0]["name"] == "Tuteur"

    stale = client.get(f"{api}/{persona_id}/locales").json()
    assert stale[0]["name"] == "Tuteur édité"
    stale_review = client.post(f"{api}/{persona_id}/locales/fr/review")
    assert stale_review.status_code == 200
    # Second review of an already-reviewed stale copy is allowed; review only
    # fails typed 409 if the stored source_hash drifts.
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalars(
            select(AiPersonaLocale)
            .where(
                AiPersonaLocale.locale == "fr",
                AiPersonaLocale.status == ContentLocaleStatus.DRAFT.value,
            )
            .order_by(AiPersonaLocale.revision.desc())
        ).first()
        assert row is not None
        row.source_hash = "0" * 64
        session.commit()
    drifted = client.post(f"{api}/{persona_id}/locales/fr/review")
    assert drifted.status_code == 409
    assert drifted.json()["detail"]["code"] == "locale_stale"


def test_user_locale_edit_is_new_version_and_old_rows_stay(client: TestClient) -> None:
    _enable(client)
    created = client.post(
        "/api/v1/personas",
        json={
            "name": "User locale versions",
            "prompt_template": "v1",
            "locales": [{"locale": "de", "name": "Eins"}],
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    version_1_id = created.json()["current_version"]["id"]
    forged = client.put(
        f"/api/v1/personas/{persona_id}/locales",
        json=[{"locale": "de", "name": "Zwei", "source": "machine"}],
    )
    assert forged.status_code == 422
    updated = client.put(
        f"/api/v1/personas/{persona_id}/locales",
        json=[{"locale": "de", "name": "Zwei"}],
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()[0]["name"] == "Zwei"
    assert updated.json()[0]["source"] == "authored"
    detail = client.get(f"/api/v1/personas/{persona_id}").json()
    assert detail["current_version"]["version"] == 2
    assert detail["current_version"]["id"] != version_1_id
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        old = session.scalars(
            select(AiPersonaLocale).where(AiPersonaLocale.version_id == version_1_id)
        ).first()
        assert old is not None and old.name == "Eins"


def test_restore_creates_new_published_version_and_clears_draft(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": "Restore target", "prompt_template": "v1"})
    persona_id = created.json()["id"]
    assert _publish(client, persona_id).status_code == 200
    assert (
        client.patch(f"{api}/{persona_id}", json={"prompt_template": "v2 draft"}).status_code == 200
    )
    diff = client.get(f"{api}/{persona_id}/versions/2/diff").json()
    assert (
        client.post(
            f"{api}/{persona_id}/publish",
            json={"change_note": "v2", "confirm_diff_hash": diff["diff_hash"]},
        ).status_code
        == 200
    )
    assert client.patch(f"{api}/{persona_id}", json={"name": "Pending draft"}).status_code == 200
    restored = client.post(f"{api}/{persona_id}/versions/1/restore")
    assert restored.status_code == 201, restored.text
    body = restored.json()
    assert body["version"] == 4
    assert body["is_current"] is True
    assert body["published_at"] is not None
    detail = client.get(f"{api}/{persona_id}").json()
    assert detail["draft"] is None
    assert detail["current_version"]["version"] == 4
    assert detail["current_version"]["prompt_template"] == "v1"
    # Version-only identity rule: identity stays live persona-level.
    assert detail["name"] == "Restore target"


def test_two_admin_publish_race_only_one_promotes(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    persona_id = client.post(api, json={"name": "Race", "prompt_template": "v1"}).json()["id"]
    assert _publish(client, persona_id).status_code == 200
    assert client.patch(f"{api}/{persona_id}", json={"prompt_template": "v2"}).status_code == 200
    diff = client.get(f"{api}/{persona_id}/versions/2/diff").json()
    first = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "first", "confirm_diff_hash": diff["diff_hash"]},
    )
    second = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "second", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "diff_changed"


# ---------------------------------------------------------------------------
# Media hardening, body cap and aggregate budget
# ---------------------------------------------------------------------------


def test_media_exif_strip_and_reencode_canonical(client: TestClient) -> None:
    _enable(client)
    import io as _io

    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMaker"
    buffer = _io.BytesIO()
    Image.new("RGB", (8, 8), (10, 20, 30)).save(buffer, format="JPEG", exif=exif.tobytes())
    raw = buffer.getvalue()
    assert b"SecretCameraMaker" in raw
    created = client.post(
        "/api/v1/personas",
        json={
            "name": "Exif persona",
            "prompt_template": "Hi",
            "avatar": {"data_url": _data_url("jpeg", raw)},
        },
    )
    assert created.status_code == 201, created.text
    canonical = created.json()["avatar"]["data_url"]
    assert "SecretCameraMaker" not in canonical
    decoded = _decode_data_url(canonical)
    assert b"SecretCameraMaker" not in decoded
    with Image.open(io.BytesIO(decoded)) as image:
        assert len(image.getexif()) == 0


def test_media_reencoded_over_cap_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(client)
    from app.services.platform import personas as personas_service

    monkeypatch.setattr(
        personas_service,
        "_encode_image",
        lambda image, mime: b"\x89PNG\r\n\x1a\n" + b"x" * (32 * 1024),
    )
    response = client.post(
        "/api/v1/personas",
        json={
            "name": "Tag over cap",
            "prompt_template": "Hi",
            "tags": [{"label": "Over", "image_url": _data_url("png", _image("png"))}],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_tags"


def test_media_aggregate_budget_and_request_body_cap(client: TestClient) -> None:
    _enable(client)
    # 8 tag images at ~32 KiB decoded + avatar 96 KiB exceeds 350 KiB decoded.
    # Build noisy compressible PNGs that decode under 32 KiB each; instead use
    # a direct service check for the aggregate budget and the middleware cap
    # end-to-end with an oversized JSON body.
    oversized_body = {
        "name": "Too big",
        "prompt_template": "Hi",
        "description": "x" * 10,
        "tags": [{"label": "Big", "image_url": "a" * (600 * 1024)}],
    }
    response = client.post("/api/v1/personas", json=oversized_body)
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "payload_too_large"

    from app.services.platform.personas import _check_media_budget

    avatar = {"data_url": "data:image/png;base64," + "A" * (96 * 1024 * 4 // 3)}
    tags = [
        {
            "label": f"Tag {index}",
            "image_url": "data:image/png;base64," + "A" * (32 * 1024 * 4 // 3),
        }
        for index in range(8)
    ]
    with pytest.raises(PersonaError) as error:
        _check_media_budget(avatar, tags)
    assert error.value.code == "media_budget_exceeded"


def test_media_validation_via_service_covers_budget_and_bombs() -> None:
    from app.services.platform.personas import (
        validate_persona_avatar,
        validate_persona_tags,
    )

    with pytest.raises(PersonaError) as error:
        validate_persona_avatar({"data_url": "data:image/webp;base64,AAAA"})
    assert error.value.code == "invalid_avatar"
    with pytest.raises(PersonaError) as animated:
        animated_bytes = io.BytesIO()
        one = Image.new("RGB", (2, 2), (255, 0, 0))
        two = Image.new("RGB", (2, 2), (0, 255, 0))
        one.save(animated_bytes, format="WEBP", save_all=True, append_images=[two])
        validate_persona_avatar({"data_url": _data_url("webp", animated_bytes.getvalue())})
    assert animated.value.code == "invalid_avatar"
    assert validate_persona_tags(None) == []
    assert validate_persona_tags([]) == []


# ---------------------------------------------------------------------------
# Skills, diff routing, defaults, duplicate, audit
# ---------------------------------------------------------------------------


def test_manual_skill_activation_and_published_pack_validation(
    client: TestClient, db_session: Session
) -> None:
    _enable(client)
    created = client.post(
        "/api/v1/personas",
        json={"name": "Skill persona", "prompt_template": "Hi"},
    ).json()
    persona_id = created["id"]
    skill = Skill(
        task="chat",
        key="chat.manualtest",
        name="Manual test",
        description=None,
        is_system=False,
    )
    db_session.add(skill)
    db_session.flush()
    active = SkillVersion(
        skill_id=skill.id,
        scope_type="system",
        scope_ref=None,
        version=1,
        system_template="Manual skill.",
        user_template="",
        is_active=True,
    )
    db_session.add(active)
    db_session.commit()
    manual = client.put(
        f"/api/v1/personas/{persona_id}/skills",
        json={
            "skills": [
                {
                    "skill_key": "chat.manualtest",
                    "skill_version_id": active.id,
                    "activation": "manual",
                }
            ]
        },
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["skills"][0]["activation"] == "manual"

    inactive = SkillVersion(
        skill_id=skill.id,
        scope_type="system",
        scope_ref=None,
        version=999,
        system_template="x",
        user_template="",
        is_active=False,
    )
    db_session.add(inactive)
    hidden_skill = Skill(
        task="chat",
        key="chat.unpublished",
        name="Unpublished",
        description=None,
        is_system=False,
    )
    db_session.add(hidden_skill)
    db_session.flush()
    db_session.add(
        SkillVersion(
            skill_id=hidden_skill.id,
            scope_type="course",
            scope_ref=str(uuid4()),
            version=1,
            system_template="x",
            user_template="",
            is_active=True,
        )
    )
    db_session.commit()
    for entry, code in (
        (
            {"skill_key": "chat.manualtest", "skill_version_id": inactive.id},
            "skill_version_invalid",
        ),
        ({"skill_key": "chat.unpublished"}, "skill_unavailable"),
        ({"skill_key": "chat.manualtest", "activation": "available"}, "activation_unsupported"),
        ({"skill_key": "does.not.exist"}, "not_chat_skill"),
    ):
        response = client.put(
            f"/api/v1/personas/{persona_id}/skills",
            json={"skills": [entry]},
        )
        assert response.status_code == 422, (entry, response.text)
        assert response.json()["detail"]["code"] == code


def test_user_diff_route_and_authz(client: TestClient) -> None:
    _enable(client)
    mine = client.post(
        "/api/v1/personas", json={"name": "Diff mine", "prompt_template": "v1"}
    ).json()
    peer = _peer(client)
    assert peer.get(f"/api/v1/personas/{mine['id']}/versions/1/diff").status_code == 404
    assert peer.get(f"/api/v1/admin/personas/{mine['id']}/versions/1/diff").status_code == 403
    own_diff = client.get(f"/api/v1/personas/{mine['id']}/versions/1/diff")
    assert own_diff.status_code == 200, own_diff.text
    assert own_diff.json()["to_version"] == 1
    admin = client.post(
        "/api/v1/admin/personas", json={"name": "System diff", "prompt_template": "v1"}
    ).json()
    admin_diff = client.get(f"/api/v1/admin/personas/{admin['id']}/versions/1/diff")
    assert admin_diff.status_code == 200
    # User visible system persona is published-only.
    assert _publish(client, admin["id"]).status_code == 200
    assert client.get(f"/api/v1/personas/{admin['id']}/versions/1/diff").status_code == 200
    assert peer.get(f"/api/v1/personas/{admin['id']}/versions/1/diff").status_code == 200


def test_admin_list_default_fields_and_default_precedence(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    builtin = db_session.scalars(select(AiPersona).where(AiPersona.key == "study-tutor")).first()
    assert builtin is not None
    persona, source, row = effective_system_default(db_session)
    assert persona is not None and persona.id == builtin.id
    assert source == "system"
    assert row is not None

    custom, _ = create_persona(db_session, scope="system", name="Config default")
    db_session.delete(row)
    db_session.add(InstanceSetting(key="ai.persona_default_key", value=custom.key))
    db_session.commit()
    persona, source, _row = effective_system_default(db_session)
    assert persona is not None and persona.id == custom.id
    assert source == "config"

    db_session.add(AiPersonaDefault(scope="system", persona_id=builtin.id, locked=False))
    db_session.commit()
    persona, source, row = effective_system_default(db_session)
    assert persona is not None and persona.id == builtin.id
    assert source == "system"

    user_persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        name="User default",
    )
    db_session.add(
        AiPersonaDefault(
            scope="user",
            user_id=user.id,
            scope_ref=profile.id,
            persona_id=user_persona.id,
        )
    )
    db_session.commit()
    chosen, _row, chosen_source = default_for_user(
        db_session, user_id=user.id, profile_id=profile.id
    )
    assert chosen is not None and chosen.id == user_persona.id
    assert chosen_source == "user"

    # Archived/deleted defaults fall through cleanly to the next tier.
    builtin.status = "archived"
    db_session.commit()
    persona, source, _row = effective_system_default(db_session)
    assert persona is not None and persona.id == custom.id
    assert source == "config"
    custom.status = "archived"
    db_session.commit()
    persona, source, _row = effective_system_default(db_session)
    assert persona is None
    assert source == "none"


def test_admin_list_reports_real_default_and_lock(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    rows = {row["id"]: row for row in client.get(api).json()}
    tutor = next(row for row in rows.values() if row["key"] == "study-tutor")
    assert tutor["is_default"] is True
    assert tutor["default_source"] == "system"
    assert tutor["inherited_default"] is False
    assert tutor["default_locked"] is False
    assert any(row["is_default"] is False for row in rows.values())

    created = client.post(api, json={"name": "Explicit default", "prompt_template": "x"}).json()
    persona_id = created["id"]
    assert _publish(client, persona_id).status_code == 200
    assert (
        client.put(
            "/api/v1/admin/personas/default?scope=system",
            json={"persona_id": persona_id},
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/admin/personas/default/lock",
            json={"locked": True},
        ).status_code
        == 200
    )
    rows = {row["id"]: row for row in client.get(api).json()}
    assert rows[persona_id]["is_default"] is True
    assert rows[persona_id]["default_source"] == "system"
    assert rows[persona_id]["default_locked"] is True
    assert rows[persona_id]["inherited_default"] is False
    tutor_row = next(row for row in rows.values() if row["key"] == "study-tutor")
    assert tutor_row["is_default"] is False


def test_dangling_defaults_clear_or_block_on_archive_and_delete(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": "Default guard", "prompt_template": "x"}).json()
    persona_id = created["id"]
    assert _publish(client, persona_id).status_code == 200
    assert (
        client.put(
            "/api/v1/admin/personas/default?scope=system",
            json={"persona_id": persona_id},
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/admin/personas/default/lock",
            json={"locked": True},
        ).status_code
        == 200
    )
    blocked_archive = client.post(f"{api}/{persona_id}/archive")
    assert blocked_archive.status_code == 409
    assert blocked_archive.json()["detail"]["code"] == "default_locked"
    blocked_delete = client.delete(f"{api}/{persona_id}")
    assert blocked_delete.status_code == 409
    assert blocked_delete.json()["detail"]["code"] == "default_locked"
    assert (
        client.put(
            "/api/v1/admin/personas/default/lock",
            json={"locked": False},
        ).status_code
        == 200
    )
    archived = client.post(f"{api}/{persona_id}/archive")
    assert archived.status_code == 200, archived.text
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalars(
            select(AiPersonaDefault).where(AiPersonaDefault.scope == "system")
        ).first()
        assert row is not None
        tutor = session.scalars(select(AiPersona).where(AiPersona.key == "study-tutor")).first()
        assert tutor is not None and row.persona_id == tutor.id


def test_admin_duplicate_copies_all_fields_and_audit_failure_rolls_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    avatar_url = _data_url("png", _image("png"))
    created = client.post(
        api,
        json={
            "name": "Duplicate source",
            "description": "Copy everything",
            "icon": "wand",
            "accent": "ai",
            "avatar": {"data_url": avatar_url},
            "tags": [{"label": "Tag"}],
            "prompt_template": "Duplicate prompt",
            "response_language": "de",
            "default_locale": "de",
            "language_notes": "Notes",
            "generation_config": {"temperature": 0.2},
            "tools": [{"tool_key": "CALC", "mode": "deny"}],
            "skills": [{"skill_key": "chat.answer", "activation": "always"}],
            "locales": [{"locale": "fr", "name": "Copie"}],
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        from app.domain.models import AiPersonaVersion

        version_row = session.get(AiPersonaVersion, source["latest_version"]["id"])
        assert version_row is not None
        locale_row = session.scalars(
            select(AiPersonaLocale).where(AiPersonaLocale.version_id == version_row.id)
        ).first()
        assert locale_row is not None
        locale_row.source = "machine"
        session.commit()
    long_name = "N" * 40
    copied = client.post(f"{api}/{source['id']}/duplicate", json={"name": long_name})
    assert copied.status_code == 201, copied.text
    copy = copied.json()
    assert copy["scope"] == "system"
    assert copy["status"] == "draft"
    assert copy["forked_from_id"] == source["id"]
    assert len(copy["name"]) == 40
    assert copy["description"] == "Copy everything"
    assert copy["icon"] == "wand"
    assert copy["accent"] == "ai"
    assert copy["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert copy["tags"] == [{"label": "Tag"}]
    assert copy["latest_version"]["prompt_template"] == "Duplicate prompt"
    assert copy["latest_version"]["generation_config"] == {"temperature": 0.2}
    assert copy["latest_version"]["default_locale"] == "de"
    assert copy["tools"][0]["mode"] == "deny"
    assert copy["skills"][0]["activation"] == "always"
    assert copy["locales"][0]["name"] == "Copie"
    assert copy["locales"][0]["source"] == "machine"
    second_name = client.post(f"{api}/{source['id']}/duplicate", json={"name": long_name})
    assert second_name.status_code == 201
    assert second_name.json()["name"] != copy["name"]
    assert len(second_name.json()["name"]) == 40

    from app.api import personas_admin

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit sink down")

    monkeypatch.setattr(personas_admin, "record_persona_audit", boom)
    with pytest.raises(RuntimeError):
        client.post(f"{api}/{source['id']}/duplicate", json={"name": "Rolled back duplicate"})
    monkeypatch.undo()
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert (
            session.scalars(
                select(AiPersona).where(AiPersona.name == "Rolled back duplicate")
            ).first()
            is None
        )


def test_audit_and_error_payloads_never_echo_persona_content(client: TestClient) -> None:
    _enable(client)
    secret = "TOP-SECRET-RAW-CONTENT"
    created = client.post(
        "/api/v1/personas",
        json={
            "name": "Redaction persona",
            "description": f"{secret}-desc",
            "prompt_template": f"{secret}-prompt",
            "language_notes": f"{secret}-notes",
            "tags": [{"label": f"{secret}-tag"}],
            "locales": [
                {
                    "locale": "de",
                    "name": f"{secret}-de",
                    "description": f"{secret}-de-desc",
                    "language_notes": f"{secret}-de-notes",
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    patched = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"prompt_template": f"{secret}-prompt-2"},
    )
    assert patched.status_code == 200
    # Validation errors do not echo the raw input either.
    invalid = client.post(
        "/api/v1/personas",
        json={"name": "Bad", "prompt_template": "x" * 8193, "description": secret},
    )
    assert invalid.status_code == 422
    assert secret not in invalid.text
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        rows = list(session.scalars(select(AuditEvent).where(AuditEvent.action.like("persona.%"))))
    assert rows
    for row in rows:
        for field in (row.action, row.resource, row.outcome):
            assert secret not in (field or "")


def test_admin_and_user_scoping_for_new_admin_actions(client: TestClient) -> None:
    _enable(client)
    private = client.post(
        "/api/v1/personas", json={"name": "Private only", "prompt_template": "x"}
    ).json()
    admin = client.post(
        "/api/v1/admin/personas", json={"name": "System only", "prompt_template": "x"}
    ).json()
    peer = _peer(client)
    for method, path, body in (
        ("delete", f"/api/v1/admin/personas/{private['id']}", None),
        ("post", f"/api/v1/admin/personas/{private['id']}/duplicate", {"name": "Nope"}),
        ("post", f"/api/v1/admin/personas/{private['id']}/locales/de/review", None),
        ("get", f"/api/v1/admin/personas/{private['id']}/locales", None),
    ):
        kwargs: dict[str, Any] = {}
        if body is not None:
            kwargs["json"] = body
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 404, (path, response.text)
    for path in (
        f"/api/v1/admin/personas/{admin['id']}/duplicate",
        f"/api/v1/admin/personas/{admin['id']}/archive",
        "/api/v1/admin/personas",
    ):
        assert peer.post(path, json={"name": "Peer"}).status_code == 403
    assert peer.delete(f"/api/v1/admin/personas/{admin['id']}").status_code == 403
    assert client.get(f"/api/v1/personas/{private['id']}").status_code == 200
    assert peer.get(f"/api/v1/personas/{admin['id']}").status_code == 404


def test_seed_icons_accents_are_contract_valid() -> None:
    schema = json.loads(
        (
            __import__("pathlib").Path(__file__).resolve().parents[2]
            / "contracts"
            / "personas"
            / "persona.schema.json"
        ).read_text()
    )
    icons = set(schema["$defs"]["persona"]["properties"]["icon"]["enum"])
    accents = set(schema["$defs"]["persona"]["properties"]["accent"]["enum"])
    assert icons == set(PERSONA_ICONS)
    assert accents == set(PERSONA_ACCENTS)
    modes = set(schema["$defs"]["toolRule"]["properties"]["mode"]["enum"])
    assert modes == {"inherit", "allow", "deny"}
