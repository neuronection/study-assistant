"""Follow-up fixes from the independent study persona evaluation (2026-12-15)."""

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
from persona_helpers import enable_personas
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import (
    AiPersona,
    AiPersonaDefault,
    AiPersonaDraft,
    AiPersonaLocale,
    AiPersonaVersion,
    InstanceSetting,
    Skill,
    SkillVersion,
)
from app.services.platform.personas import (
    PersonaError,
    persona_for_write,
    update_persona,
)


def _enable(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def _image(kind: str = "png", *, size: tuple[int, int] = (8, 8)) -> bytes:
    fmt = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[kind]
    buffer = io.BytesIO()
    # Deterministic noise-like pattern keeps the encoded bytes realistic.
    image = Image.new("RGB", size)
    for y in range(size[1]):
        for x in range(size[0]):
            image.putpixel(
                (x, y),
                (
                    (x * 37 + y * 11) % 256,
                    (x * 13 + y * 53) % 256,
                    (x * 7 + y * 29) % 256,
                ),
            )
    image.save(buffer, format=fmt)
    return buffer.getvalue()


def _data_url(kind: str, payload: bytes) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(payload).decode()}"


def _decode_data_url(url: str) -> bytes:
    _, _, encoded = url.partition(",")
    return base64.b64decode(encoded)


def _publish(client: TestClient, persona_id: str) -> Any:
    diff = client.get(f"/api/v1/admin/personas/{persona_id}/versions/1/diff").json()
    return client.post(
        f"/api/v1/admin/personas/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
    )


def _peer(client: TestClient) -> TestClient:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(
        app, email=f"peer-{uuid4().hex[:8]}@study.local", is_admin=False
    )
    return TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


# ---------------------------------------------------------------------------
# B1 — discard must remove unpublished working versions; publish cannot
# promote discarded content.
# ---------------------------------------------------------------------------


def test_publish_after_discard_never_promotes_discarded_content(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    persona_id = client.post(
        api, json={"name": "Discard publish", "prompt_template": "published v1"}
    ).json()["id"]
    assert _publish(client, persona_id).status_code == 200

    patched = client.patch(
        f"{api}/{persona_id}",
        json={"prompt_template": "discarded secret content"},
    )
    assert patched.status_code == 200, patched.text
    draft_version = patched.json()["current_version"]["version"]
    discarded = client.post(f"{api}/{persona_id}/draft/discard")
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["current_version"]["prompt_template"] == "published v1"

    # The unpublished draft/working version is gone from version history.
    versions = client.get(f"{api}/{persona_id}/versions").json()
    assert [row["version"] for row in versions] == [1]
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert session.scalars(select(AiPersonaDraft)).first() is None
        row = session.get(
            AiPersonaVersion,
            discarded.json()["current_version"]["id"],
        )
        assert row is not None and row.version == 1
        assert (
            session.scalars(
                select(AiPersonaVersion).where(
                    AiPersonaVersion.persona_id == persona_id,
                    AiPersonaVersion.published_at.is_(None),
                )
            ).all()
            == []
        )

    # Publishing now is an idempotent no-op for the current version (never the
    # discarded draft content), and a stale hash conflicts.
    diff = client.get(f"{api}/{persona_id}/versions/1/diff").json()
    stale = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "stale", "confirm_diff_hash": "old-hash"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "diff_changed"
    idempotent = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "same", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert idempotent.status_code == 200, idempotent.text
    assert idempotent.json()["version"] == 1
    assert idempotent.json()["prompt_template"] == "published v1"
    admin_detail = client.get(f"{api}/{persona_id}").json()
    assert admin_detail["current_version"]["prompt_template"] == "published v1"
    assert "discarded secret content" not in json.dumps(admin_detail)
    assert draft_version == 2

    # An orphan unpublished version with no draft must never be promoted by a
    # draft-less publish either.
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        orphan = AiPersonaVersion(
            persona_id=persona_id,
            version=3,
            default_locale="en",
            prompt_template="orphan discarded content",
            template_engine="restricted",
            variables_schema={},
            response_language="auto",
            language_notes="",
            generation_config={},
            content_hash="orphan-hash",
            published_at=None,
        )
        session.add(orphan)
        session.commit()
    orphan_diff = client.get(f"{api}/{persona_id}/versions/3/diff").json()
    rejected = client.post(
        f"{api}/{persona_id}/publish",
        json={
            "change_note": "orphan",
            "confirm_diff_hash": orphan_diff["diff_hash"],
        },
    )
    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "no_draft"


# ---------------------------------------------------------------------------
# B4 — expected_revision CAS lives inside the service lock (both scopes).
# ---------------------------------------------------------------------------


def test_concurrent_patch_cas_one_wins_one_conflicts_system_and_user(
    client: TestClient,
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    persona_id = client.post(api, json={"name": "CAS system", "prompt_template": "v1"}).json()["id"]
    assert _publish(client, persona_id).status_code == 200
    first = client.patch(f"{api}/{persona_id}", json={"prompt_template": "draft base"})
    assert first.status_code == 200
    expected = first.json()["draft"]["revision"]

    with (
        client.app.state.session_factory() as session_a,  # type: ignore[attr-defined]
        client.app.state.session_factory() as session_b,  # type: ignore[attr-defined]
    ):
        persona_a = persona_for_write(session_a, persona_id, user_id="", profile_id="", admin=True)
        persona_b = persona_for_write(session_b, persona_id, user_id="", profile_id="", admin=True)
        update_persona(
            session_a,
            persona_a,
            actor_id=None,
            prompt_template="winner draft",
            expected_revision=expected,
        )
        session_a.commit()
        with pytest.raises(PersonaError) as conflict:
            update_persona(
                session_b,
                persona_b,
                actor_id=None,
                prompt_template="loser draft",
                expected_revision=expected,
            )
        assert conflict.value.code == "diff_changed"
        session_b.rollback()

    detail = client.get(f"{api}/{persona_id}").json()
    assert detail["current_version"]["prompt_template"] == "winner draft"
    # Route-level stale PATCH is 409 with the same typed conflict.
    stale = client.patch(
        f"{api}/{persona_id}",
        json={"prompt_template": "stale route writer", "expected_revision": expected - 1},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "diff_changed"

    user_created = client.post(
        "/api/v1/personas",
        json={"name": "CAS user", "prompt_template": "user v1"},
    ).json()
    user_id = user_created["id"]
    with (
        client.app.state.session_factory() as session_a,  # type: ignore[attr-defined]
        client.app.state.session_factory() as session_b,  # type: ignore[attr-defined]
    ):
        # Resolve the bound profile for the fixture user through the route's
        # own profile helper by querying the latest persona row.
        row = session_a.get(AiPersona, user_id)
        assert row is not None
        persona_a = persona_for_write(
            session_a, user_id, user_id=row.user_id or "", profile_id=row.scope_ref or ""
        )
        persona_b = persona_for_write(
            session_b, user_id, user_id=row.user_id or "", profile_id=row.scope_ref or ""
        )
        update_persona(
            session_a,
            persona_a,
            actor_id=None,
            prompt_template="user winner",
            expected_revision=1,
        )
        session_a.commit()
        with pytest.raises(PersonaError) as conflict:
            update_persona(
                session_b,
                persona_b,
                actor_id=None,
                prompt_template="user loser",
                expected_revision=1,
            )
        assert conflict.value.code == "diff_changed"
        session_b.rollback()
    user_detail = client.get(f"/api/v1/personas/{user_id}").json()
    assert user_detail["current_version"]["prompt_template"] == "user winner"
    user_stale = client.patch(
        f"/api/v1/personas/{user_id}",
        json={"prompt_template": "user stale", "expected_revision": 1},
    )
    assert user_stale.status_code == 409
    assert user_stale.json()["detail"]["code"] == "diff_changed"


# ---------------------------------------------------------------------------
# M1 — locale source is server-controlled provenance.
# ---------------------------------------------------------------------------


def test_locale_source_cannot_be_forged_and_unchanged_machine_is_preserved(
    client: TestClient,
) -> None:
    _enable(client)
    created = client.post(
        "/api/v1/personas",
        json={"name": "Provenance", "prompt_template": "Hi"},
    ).json()
    persona_id = created["id"]
    forged = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"locales": [{"locale": "de", "name": "Deutsch", "source": "machine"}]},
    )
    assert forged.status_code == 422
    ok = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"locales": [{"locale": "de", "name": "Deutsch", "description": "Text"}]},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["locales"][0]["source"] == "authored"

    # Server-side translation marks the row machine; an unchanged write (no
    # source field, same content) preserves it, while changing content reverts
    # provenance to authored.
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalars(select(AiPersonaLocale).where(AiPersonaLocale.locale == "de")).first()
        assert row is not None
        row.source = "machine"
        session.commit()
    unchanged = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"locales": [{"locale": "de", "name": "Deutsch", "description": "Text"}]},
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["locales"][0]["source"] == "machine"
    changed = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"locales": [{"locale": "de", "name": "Deutsch", "description": "Edited"}]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["locales"][0]["source"] == "authored"


# ---------------------------------------------------------------------------
# M2 — validation errors never echo raw input.
# ---------------------------------------------------------------------------


def test_validation_errors_redact_tags_locales_icons_and_skill_text(
    client: TestClient, db_session: Session
) -> None:
    _enable(client)
    secret = "TOP-SECRET-RAW-INPUT"
    long_label = f"{secret}-" + "x" * 30
    cases = [
        {
            "name": "Dup tags",
            "prompt_template": "Hi",
            "tags": [{"label": secret}, {"label": secret.lower()}],
        },
        {
            "name": "Long tag",
            "prompt_template": "Hi",
            "tags": [{"label": long_label}],
        },
        {
            "name": "Bad locale",
            "prompt_template": "Hi",
            "locales": [{"locale": f"!!{secret}!!", "name": "N"}],
        },
        {"name": "Bad default locale", "prompt_template": "Hi", "default_locale": f"!!{secret}!!"},
        {"name": "Bad icon", "prompt_template": "Hi", "icon": secret},
        {"name": "Bad accent", "prompt_template": "Hi", "accent": secret},
        {
            "name": "Bad skill",
            "prompt_template": "Hi",
            "skills": [{"skill_key": secret, "activation": "off"}],
        },
        {"name": "Bad variable", "prompt_template": "{{secret_variable_name}}"},
        {
            "name": "Bad tool",
            "prompt_template": "Hi",
            "tools": [
                {"tool_key": secret, "mode": "allow"},
                {"tool_key": secret, "mode": "deny"},
            ],
        },
    ]
    for index, body in enumerate(cases):
        response = client.post("/api/v1/personas", json=body)
        assert response.status_code == 422, (index, response.text)
        assert secret not in response.text, (index, response.text)
        assert "secret_variable_name" not in response.text, (index, response.text)
        assert "!!" not in response.text or index == 3

    # A known chat skill with a raw key in a duplicate entry must not echo it
    # beyond the skill schema key validation (schema errors carry no value).
    skill = Skill(
        task="chat",
        key=f"chat.{secret.lower()}",
        name="Secret skill",
        description=None,
        is_system=False,
    )
    db_session.add(skill)
    db_session.flush()
    db_session.add(
        SkillVersion(
            skill_id=skill.id,
            scope_type="system",
            scope_ref=None,
            version=1,
            system_template="x",
            user_template="",
            is_active=True,
        )
    )
    db_session.commit()
    ok = client.post(
        "/api/v1/personas",
        json={"name": "Skill ok", "prompt_template": "Hi"},
    ).json()
    secret_skill = f"chat.{secret.lower()}"
    invalid_skill = client.put(
        f"/api/v1/personas/{ok['id']}/skills",
        json={
            "skills": [
                {"skill_key": secret_skill, "activation": "off"},
                {"skill_key": secret_skill, "activation": "manual"},
            ]
        },
    )
    assert invalid_skill.status_code == 422
    assert secret not in invalid_skill.text


# ---------------------------------------------------------------------------
# M3 — body cap is enforced for chunked / unknown-length bodies.
# ---------------------------------------------------------------------------


def test_chunked_persona_body_cap_and_valid_chunked_request(client: TestClient) -> None:
    _enable(client)
    oversized = json.dumps({"name": "Chunked big", "prompt_template": "x" * (600 * 1024)}).encode()
    chunks = [oversized[index : index + 64 * 1024] for index in range(0, len(oversized), 64 * 1024)]
    response = client.post(
        "/api/v1/personas",
        content=iter(chunks),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413, response.text
    assert response.json()["detail"]["code"] == "payload_too_large"

    valid = json.dumps({"name": "Chunked valid", "prompt_template": "Hello"}).encode()
    valid_chunks = [valid[:10], valid[10:40], valid[40:]]
    created = client.post(
        "/api/v1/personas",
        content=iter(valid_chunks),
        headers={"Content-Type": "application/json"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["current_version"]["prompt_template"] == "Hello"


# ---------------------------------------------------------------------------
# M4 — list/bootstrap thumbnails, pagination bounds, media kill switch.
# ---------------------------------------------------------------------------


def test_list_bootstrap_media_projection_pagination_and_kill_switch(
    client: TestClient,
) -> None:
    _enable(client)
    avatar_full = _data_url("png", _image("png", size=(256, 256)))
    tag_full = _data_url("png", _image("png", size=(128, 128)))
    created = client.post(
        "/api/v1/personas",
        json={
            "name": "Media budget",
            "prompt_template": "Hi",
            "avatar": {"data_url": avatar_full},
            "tags": [{"label": f"T{index}", "image_url": tag_full} for index in range(8)],
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    detail = client.get(f"/api/v1/personas/{persona_id}").json()
    list_row = next(row for row in client.get("/api/v1/personas").json() if row["id"] == persona_id)
    boot_row = next(
        row
        for row in client.get("/api/v1/personas/bootstrap").json()["personas"]
        if row["id"] == persona_id
    )
    assert detail["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert list_row["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert list_row["avatar"]["data_url"] != detail["avatar"]["data_url"]
    with Image.open(io.BytesIO(_decode_data_url(detail["avatar"]["data_url"]))) as image:
        assert max(image.size) == 256
    with Image.open(io.BytesIO(_decode_data_url(list_row["avatar"]["data_url"]))) as image:
        assert max(image.size) <= 128
    with Image.open(io.BytesIO(_decode_data_url(list_row["tags"][0]["image_url"]))) as image:
        assert max(image.size) <= 64
    assert len(list_row["tags"]) == 8
    assert all(tag["image_url"].startswith("data:image/") for tag in list_row["tags"])
    assert boot_row["avatar"]["data_url"] == list_row["avatar"]["data_url"]
    assert "http://" not in json.dumps(list_row) and "https://" not in json.dumps(list_row)

    # Pagination bounds keep list/bootstrap payloads finite.
    limited = client.get("/api/v1/personas?limit=1&offset=0").json()
    assert len(limited) <= 1
    boot_limited = client.get("/api/v1/personas/bootstrap?limit=1&offset=0").json()
    assert len(boot_limited["personas"]) <= 1
    too_large = client.get("/api/v1/personas?limit=201")
    assert too_large.status_code == 422

    # Remote image URLs are rejected (data-only contract).
    remote = client.post(
        "/api/v1/personas",
        json={
            "name": "Remote image",
            "prompt_template": "Hi",
            "tags": [{"label": "Remote", "image_url": "https://example.test/a.png"}],
        },
    )
    assert remote.status_code == 422

    # Media kill switch hides stored media and refuses new media.
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        session.add(InstanceSetting(key="ai.personas_media_enabled", value="false"))
        session.commit()
    hidden_detail = client.get(f"/api/v1/personas/{persona_id}").json()
    assert hidden_detail["avatar"] is None
    assert hidden_detail["tags"] == []
    hidden_list = next(
        row for row in client.get("/api/v1/personas").json() if row["id"] == persona_id
    )
    assert hidden_list["avatar"] is None and hidden_list["tags"] == []
    blocked = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"tags": [{"label": "Changed"}]},
    )
    assert blocked.status_code == 422
    assert blocked.json()["detail"]["code"] == "media_disabled"
    changed_avatar = _data_url("png", _image("png", size=(32, 32)))
    blocked_avatar = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={"avatar": {"data_url": changed_avatar}},
    )
    assert blocked_avatar.status_code == 422
    assert blocked_avatar.json()["detail"]["code"] == "media_disabled"

    # The editor always submits the hidden null/[] media placeholders; an
    # unrelated edit must still save and keep stored media intact.
    unrelated = client.patch(
        f"/api/v1/personas/{persona_id}",
        json={
            "name": "Media budget renamed",
            "description": "edited while media hidden",
            "avatar": None,
            "tags": [],
        },
    )
    assert unrelated.status_code == 200, unrelated.text
    assert unrelated.json()["name"] == "Media budget renamed"
    assert unrelated.json()["avatar"] is None and unrelated.json()["tags"] == []
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        setting = session.scalars(
            select(InstanceSetting).where(InstanceSetting.key == "ai.personas_media_enabled")
        ).first()
        assert setting is not None
        setting.value = "true"
        session.commit()
    restored = client.get(f"/api/v1/personas/{persona_id}").json()
    assert restored["name"] == "Media budget renamed"
    assert restored["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert len(restored["tags"]) == 8


# ---------------------------------------------------------------------------
# M5 — inherited_default is gated by the effective default identity.
# ---------------------------------------------------------------------------


def test_admin_list_inherited_default_only_for_effective_config_or_builtin(
    client: TestClient,
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": "Config default", "prompt_template": "x"}).json()
    assert _publish(client, created["id"]).status_code == 200
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalars(
            select(AiPersonaDefault).where(AiPersonaDefault.scope == "system")
        ).first()
        if row is not None:
            session.delete(row)
        session.add(InstanceSetting(key="ai.persona_default_key", value=created["key"]))
        session.commit()
    rows = {row["id"]: row for row in client.get(api).json()}
    assert rows[created["id"]]["is_default"] is True
    assert rows[created["id"]]["default_source"] == "config"
    assert rows[created["id"]]["inherited_default"] is True
    assert all(
        row["inherited_default"] is False
        for persona_id, row in rows.items()
        if persona_id != created["id"]
    )
    # Built-in fallback follows the same gating.
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        setting = session.get(InstanceSetting, "ai.persona_default_key")
        assert setting is not None
        session.delete(setting)
        session.commit()
    rows = {row["id"]: row for row in client.get(api).json()}
    tutor = next(row for row in rows.values() if row["key"] == "study-tutor")
    assert tutor["is_default"] is True
    assert tutor["default_source"] == "builtin"
    assert tutor["inherited_default"] is True
    assert all(
        row["inherited_default"] is False
        for persona_id, row in rows.items()
        if persona_id != tutor["id"]
    )


# ---------------------------------------------------------------------------
# M6 — admin previews unpublished draft/system content; user route authz.
# ---------------------------------------------------------------------------


def test_admin_preview_uses_draft_and_unpublished_system_rows(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    persona_id = client.post(api, json={"name": "Preview draft", "prompt_template": "v1"}).json()[
        "id"
    ]
    assert _publish(client, persona_id).status_code == 200
    patched = client.patch(
        f"{api}/{persona_id}",
        json={"prompt_template": "Draft v2 content"},
    )
    assert patched.status_code == 200, patched.text
    preview = client.post(
        f"{api}/{persona_id}/preview",
        json={"sample": {"user": {"first_name": "Sam"}}},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["rendered_persona_layer"] == "Draft v2 content"
    # A draft-only (never published) system persona is previewable by admin,
    # hidden from user preview.
    fresh = client.post(
        api, json={"name": "Unpublished system", "prompt_template": "Secret draft"}
    ).json()
    admin_preview = client.post(
        f"{api}/{fresh['id']}/preview",
        json={"sample": {}},
    )
    assert admin_preview.status_code == 200, admin_preview.text
    assert admin_preview.json()["rendered_persona_layer"] == "Secret draft"
    assert client.post(f"/api/v1/personas/{fresh['id']}/preview", json={}).status_code == 404
    peer = _peer(client)
    denied = peer.post(f"{api}/{fresh['id']}/preview", json={})
    assert denied.status_code == 403


def test_editor_payload_fixture_passes_fastapi_closed_schemas(client: TestClient) -> None:
    _enable(client)
    from pathlib import Path

    fixture = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "frontend"
            / "src"
            / "features"
            / "settings"
            / "personas"
            / "personaEditorPayload.fixture.json"
        ).read_text()
    )
    api = "/api/v1/admin/personas"
    created = client.post(api, json=fixture["create_payload"])
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    assert created.json()["locales"][0]["locale"] == "fr-CA"
    assert created.json()["skills"][0]["activation"] == "always"
    assert created.json()["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert created.json()["tags"][1]["image_url"].startswith("data:image/png;base64,")
    tools = {row["tool_key"]: row["mode"] for row in created.json()["tools"]}
    assert tools == {"CALC": "inherit", "SEARCH": "allow"}

    patched = client.patch(f"{api}/{persona_id}", json=fixture["patch_payload"])
    assert patched.status_code == 200, patched.text
    assert patched.json()["current_version"]["default_locale"] == "fr-CA"
    # extra="forbid": library camelCase names are rejected at the boundary.
    library_named = dict(fixture["create_payload"])
    library_named["avatarUrl"] = library_named.pop("avatar")
    rejected = client.post(api, json=library_named)
    assert rejected.status_code == 422

    version = patched.json()["current_version"]["version"]
    diff = client.get(f"{api}/{persona_id}/versions/{version}/diff").json()
    publish_body = {
        **fixture["publish_payload"],
        "confirm_diff_hash": diff["diff_hash"],
    }
    published = client.post(f"{api}/{persona_id}/publish", json=publish_body)
    assert published.status_code == 200, published.text
    assert published.json()["version"] == version


def test_unlocked_dangling_default_is_reassigned_on_delete(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": "Dangling unlocked", "prompt_template": "x"}).json()
    assert _publish(client, created["id"]).status_code == 200
    set_default = client.put(
        f"{api}/default?scope=system",
        json={"persona_id": created["id"]},
    )
    assert set_default.status_code == 200, set_default.text
    deleted = client.delete(f"{api}/{created['id']}")
    assert deleted.status_code == 204, deleted.text
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        row = session.scalars(
            select(AiPersonaDefault).where(AiPersonaDefault.scope == "system")
        ).first()
        tutor = session.scalars(select(AiPersona).where(AiPersona.key == "study-tutor")).first()
        assert tutor is not None
        assert row is not None
        assert row.persona_id == tutor.id
        assert row.locked is False


def test_admin_media_kill_switch_allows_unrelated_save_and_rejects_changed_avatar(
    client: TestClient,
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    avatar = _data_url("png", _image("png", size=(64, 64)))
    tag = _data_url("png", _image("png", size=(32, 32)))
    created = client.post(
        api,
        json={
            "name": "Admin media hidden",
            "prompt_template": "Hi",
            "avatar": {"data_url": avatar},
            "tags": [{"label": "T", "image_url": tag}],
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        session.add(InstanceSetting(key="ai.personas_media_enabled", value="false"))
        session.commit()
    hidden = client.get(f"{api}/{persona_id}").json()
    assert hidden["avatar"] is None and hidden["tags"] == []
    unrelated = client.patch(
        f"{api}/{persona_id}",
        json={
            "name": "Admin media renamed",
            "description": "edited while hidden",
            "avatar": None,
            "tags": [],
        },
    )
    assert unrelated.status_code == 200, unrelated.text
    assert unrelated.json()["name"] == "Admin media renamed"
    assert unrelated.json()["avatar"] is None and unrelated.json()["tags"] == []
    different_avatar = _data_url("png", _image("png", size=(32, 32)))
    changed_avatar = client.patch(
        f"{api}/{persona_id}",
        json={"avatar": {"data_url": different_avatar}},
    )
    assert changed_avatar.status_code == 422, changed_avatar.text
    assert changed_avatar.json()["detail"]["code"] == "media_disabled"
    changed_tags = client.patch(
        f"{api}/{persona_id}",
        json={"tags": [{"label": "Changed", "image_url": tag}]},
    )
    assert changed_tags.status_code == 422, changed_tags.text
    assert changed_tags.json()["detail"]["code"] == "media_disabled"
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        setting = session.scalars(
            select(InstanceSetting).where(InstanceSetting.key == "ai.personas_media_enabled")
        ).first()
        assert setting is not None
        setting.value = "true"
        session.commit()
    restored = client.get(f"{api}/{persona_id}").json()
    assert restored["name"] == "Admin media renamed"
    assert restored["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert len(restored["tags"]) == 1


def test_restore_unpublished_draft_version_copies_tools_and_locales(
    client: TestClient,
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    created = client.post(
        api,
        json={
            "name": "Restore draft version",
            "prompt_template": "draft prompt",
            "locales": [{"locale": "de", "name": "Deutsch"}],
            "tools": [{"tool_key": "CALC", "mode": "deny"}],
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    assert created.json()["current_version"] is None
    assert created.json()["latest_version"]["version"] == 1
    restored = client.post(f"{api}/{persona_id}/versions/1/restore")
    assert restored.status_code in (200, 201), restored.text
    assert restored.json()["version"] == 2
    detail = client.get(f"{api}/{persona_id}").json()
    assert detail["locales"][0]["locale"] == "de"
    assert detail["locales"][0]["name"] == "Deutsch"
    assert [(row["tool_key"], row["mode"]) for row in detail["tools"]] == [("CALC", "deny")]
    versions = client.get(f"{api}/{persona_id}/versions").json()
    assert [row["version"] for row in versions] == [2]
