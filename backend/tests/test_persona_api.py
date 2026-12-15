"""Persona API: CRUD, profile scoping, validation codes and admin lifecycle."""

from __future__ import annotations

import base64
import io
from typing import Any

from conftest import mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import create_persona, create_user_profile, enable_personas
from PIL import Image
from sqlalchemy import select

from app.domain.models import AuditEvent


def enable(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def other_user_client(client: TestClient, email: str = "other@study.local") -> TestClient:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    return TestClient(
        app,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
            "X-Profile-Id": profile,
        },
    )


def _data_url(kind: str, payload: bytes) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(payload).decode()}"


def _image_bytes(kind: str, *, size: tuple[int, int] = (2, 2)) -> bytes:
    fmt = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[kind]
    buffer = io.BytesIO()
    Image.new("RGB", size, (40, 120, 200)).save(buffer, format=fmt)
    return buffer.getvalue()


def _png(extra: int = 0) -> bytes:
    data = _image_bytes("png")
    return data + (b"\x00" * extra) if extra else data


def _jpeg(extra: int = 0) -> bytes:
    data = _image_bytes("jpeg")
    return data + (b"\x00" * extra) if extra else data


def persona_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "My tutor",
        "description": "Warm and concise",
        "icon": "graduation-cap",
        "accent": "ai",
        "prompt_template": "Hello {{user.display_name}}.",
        "variables_schema": {"user.display_name": {}},
        "response_language": "auto",
        "language_notes": "Prefer short paragraphs.",
    }
    body.update(overrides)
    return body


def test_user_create_list_get_patch_delete(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json=persona_body())
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["scope"] == "user"
    assert row["status"] == "published"
    assert row["current_version"]["version"] == 1
    assert row["key"]

    listed = client.get("/api/v1/personas")
    assert listed.status_code == 200
    keys = {entry["key"] for entry in listed.json()}
    assert row["key"] in keys
    assert "study-tutor" in keys  # built-in default stays visible

    detail = client.get(f"/api/v1/personas/{row['id']}")
    assert detail.status_code == 200
    assert detail.json()["current_version"]["prompt_template"].startswith("Hello")

    patched = client.patch(
        f"/api/v1/personas/{row['id']}",
        json={"name": "My renamed tutor", "prompt_template": "Version two."},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "My renamed tutor"
    assert patched.json()["current_version"]["version"] == 2

    deleted = client.delete(f"/api/v1/personas/{row['id']}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/personas/{row['id']}").status_code == 404
    assert client.post("/api/v1/personas", json=persona_body(name="Another")).status_code == 201


def test_persona_avatar_and_tags_roundtrip_bootstrap_and_duplicate(client: TestClient) -> None:
    enable(client)
    avatar_url = _data_url("png", _png())
    logo_url = _data_url("webp", _image_bytes("webp"))
    created = client.post(
        "/api/v1/personas",
        json=persona_body(
            name="Media persona",
            avatar={"data_url": avatar_url},
            tags=[
                {"label": "  Study  ", "icon": " 📚 ", "image_url": logo_url},
                {"label": "Calm", "icon": "   ", "image_url": ""},
            ],
        ),
    )
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["avatar"]["data_url"].startswith("data:image/png;base64,")
    assert row["tags"][0]["label"] == "Study"
    assert row["tags"][0]["icon"] == "📚"
    assert row["tags"][0]["image_url"].startswith("data:image/webp;base64,")
    assert row["tags"][1] == {"label": "Calm"}
    saved_avatar = row["avatar"]
    saved_tags = row["tags"]

    listed = client.get("/api/v1/personas").json()
    listed_row = next(entry for entry in listed if entry["id"] == row["id"])
    assert listed_row["avatar"] == saved_avatar
    assert listed_row["tags"] == saved_tags
    builtin = next(entry for entry in listed if entry["key"] == "study-tutor")
    assert builtin["avatar"] is None
    assert builtin["tags"] == []

    detail = client.get(f"/api/v1/personas/{row['id']}").json()
    assert detail["avatar"] == saved_avatar
    assert detail["tags"] == saved_tags
    bootstrap = client.get("/api/v1/personas/bootstrap").json()
    boot_row = next(entry for entry in bootstrap["personas"] if entry["id"] == row["id"])
    assert boot_row["avatar"] == saved_avatar
    assert boot_row["tags"] == saved_tags

    # Omitted fields leave existing avatar/tags untouched.
    untouched = client.patch(f"/api/v1/personas/{row['id']}", json={"name": "Media persona 2"})
    assert untouched.status_code == 200, untouched.text
    assert untouched.json()["avatar"] == saved_avatar
    assert untouched.json()["tags"] == saved_tags

    # Explicit avatar null clears; tags replaces.
    cleared = client.patch(
        f"/api/v1/personas/{row['id']}",
        json={"avatar": None, "tags": [{"label": "Focus"}]},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["avatar"] is None
    assert cleared.json()["tags"] == [{"label": "Focus"}]

    reset = client.patch(
        f"/api/v1/personas/{row['id']}",
        json={
            "avatar": {"data_url": avatar_url},
            "tags": [{"label": "Copy tag", "image_url": logo_url}],
        },
    )
    assert reset.status_code == 200, reset.text
    reset_avatar = reset.json()["avatar"]
    reset_tags = reset.json()["tags"]
    copied = client.post(f"/api/v1/personas/{row['id']}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    assert copied.json()["avatar"] == reset_avatar
    assert copied.json()["tags"] == reset_tags


def test_persona_avatar_and_tag_validation_is_typed_422(client: TestClient) -> None:
    enable(client)
    oversized_avatar = _data_url("png", _png(96 * 1024))
    oversized_logo = _data_url("png", _png(32 * 1024))
    animated = io.BytesIO()
    first = Image.new("RGB", (2, 2), (255, 0, 0))
    second = Image.new("RGB", (2, 2), (0, 255, 0))
    first.save(animated, format="PNG", save_all=True, append_images=[second])
    avatar_cases = [
        # bad MIME
        "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        # remote URL
        "https://example.test/avatar.png",
        # SVG data URL
        "data:image/svg+xml;base64,PHN2Zy8+",
        # bad base64 (matches the regex but fails decoding)
        "data:image/png;base64,A",
        # oversize avatar (decoded > 96 KiB)
        oversized_avatar,
        # magic bytes do not match the declared type
        _data_url("jpeg", _png()),
        # corrupt/truncated image bytes
        _data_url("png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 8),
        # animated image
        _data_url("png", animated.getvalue()),
        # dimension bomb (header > 4096)
        _data_url("png", _image_bytes("png", size=(5000, 2))),
    ]
    for index, avatar in enumerate(avatar_cases):
        response = client.post(
            "/api/v1/personas",
            json=persona_body(name=f"Bad avatar {index}", avatar={"data_url": avatar}),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "invalid_avatar"

    tag_cases = [
        [{"label": "   "}],
        [{"label": "Study"}, {"label": " study "}],
        [{"label": f"Tag {index}"} for index in range(9)],
        [{"label": "Ok", "icon": "x" * 17}],
        [{"label": "Ok", "image_url": oversized_logo}],
        [{"label": "Ok", "image_url": _data_url("png", _jpeg())}],
        [{"label": "Ok", "image_url": "https://example.test/logo.png"}],
    ]
    for index, tags in enumerate(tag_cases):
        response = client.post(
            "/api/v1/personas",
            json=persona_body(name=f"Bad tags {index}", tags=tags),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "invalid_tags"


def test_admin_persona_avatar_and_tags(client: TestClient) -> None:
    api = "/api/v1/admin/personas"
    avatar_url = _data_url("jpeg", _jpeg())
    created = client.post(
        api,
        json={
            "name": "Admin media persona",
            "prompt_template": "Admin media overlay",
            "avatar": {"data_url": avatar_url},
            "tags": [{"label": "Admin"}],
        },
    )
    assert created.status_code == 201, created.text
    persona = created.json()
    assert persona["avatar"]["data_url"].startswith("data:image/jpeg;base64,")
    assert persona["tags"] == [{"label": "Admin"}]

    patched = client.patch(
        f"{api}/{persona['id']}",
        json={"avatar": None, "tags": [{"label": "Updated", "icon": "★"}]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["avatar"] is None
    assert patched.json()["tags"] == [{"label": "Updated", "icon": "★"}]

    bad = client.post(
        api,
        json={
            "name": "Admin bad avatar",
            "prompt_template": "x",
            "avatar": {"data_url": _data_url("png", _jpeg())},
        },
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "invalid_avatar"


def test_duplicate_name_is_409(client: TestClient) -> None:
    enable(client)
    assert client.post("/api/v1/personas", json=persona_body(name="Same")).status_code == 201
    duplicate = client.post("/api/v1/personas", json=persona_body(name=" same "))
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "duplicate_name"


def test_foreign_and_admin_private_rows_are_hidden_404(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json=persona_body(name="Private")).json()
    other = other_user_client(client)
    assert other.get(f"/api/v1/personas/{created['id']}").status_code == 404
    assert (
        other.patch(f"/api/v1/personas/{created['id']}", json={"name": "stolen"}).status_code == 404
    )
    assert other.delete(f"/api/v1/personas/{created['id']}").status_code == 404

    admin_read = client.get(f"/api/v1/admin/personas/{created['id']}")
    assert admin_read.status_code == 404
    admin_list = client.get("/api/v1/admin/personas").json()
    assert all(row["scope"] == "system" for row in admin_list)
    assert created["id"] not in {row["id"] for row in admin_list}


def test_client_scope_and_provider_fields_are_rejected(client: TestClient) -> None:
    enable(client)
    for field, value in (
        ("scope", "system"),
        ("scope_ref", "profile-1"),
        ("user_id", "user-1"),
        ("model", "openai/gpt"),
        ("provider", "openai"),
    ):
        response = client.post("/api/v1/personas", json={**persona_body(), field: value})
        assert response.status_code == 422, (field, response.text)


def test_validation_codes_are_named(client: TestClient) -> None:
    enable(client)
    unknown = client.post(
        "/api/v1/personas",
        json=persona_body(
            name="Unknown var",
            prompt_template="Hi {{page.route}}",
            variables_schema={"page.route": {}},
        ),
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "unknown_variable"

    engine = client.post(
        "/api/v1/personas",
        json=persona_body(name="Engine", template_engine="jinja_sandboxed"),
    )
    assert engine.status_code == 422
    assert engine.json()["detail"]["code"] == "engine_not_assignable"

    generation = client.post(
        "/api/v1/personas",
        json=persona_body(name="Generation", generation_config={"temperature": 0.5}),
    )
    assert generation.status_code == 201
    provider = client.post(
        "/api/v1/personas",
        json=persona_body(name="Provider", generation_config={"provider": "openai"}),
    )
    assert provider.status_code == 422
    assert provider.json()["detail"]["code"] == "generation_config_invalid"


def test_duplicate_copies_and_copyable_false_is_403(client: TestClient) -> None:
    enable(client)
    source = client.post(
        "/api/v1/personas",
        json=persona_body(
            name="Copy me",
            tools=[{"tool_key": "CALC", "mode": "deny"}],
            locales=[{"locale": "de", "name": "Kopiere mich"}],
        ),
    ).json()
    copied = client.post(f"/api/v1/personas/{source['id']}/duplicate", json={"name": "My copy"})
    assert copied.status_code == 201, copied.text
    assert copied.json()["forked_from_id"] == source["id"]
    assert copied.json()["tools"][0]["tool_key"] == "CALC"

    locked = client.post("/api/v1/personas", json=persona_body(name="No copy", copyable=False))
    assert locked.status_code == 201
    denied = client.post(f"/api/v1/personas/{locked.json()['id']}/duplicate", json={})
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "not_copyable"


def test_duplicate_drops_a_stale_tool_and_names_it(client: TestClient) -> None:
    enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        user, profile = create_user_profile(session, email="stale@study.local")
        persona, _version = create_persona(
            session,
            scope="user",
            user_id=user.id,
            profile_id=profile.id,
            name="Stale tools",
            rules=(("REMOVED_TOOL", "deny"), ("CALC", "allow")),
        )
        persona_id = persona.id
        profile_id = profile.id
    cookie, csrf, _bound = mint_session(app, email="stale@study.local")
    scoped = TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile_id},
    )
    copied = scoped.post(f"/api/v1/personas/{persona_id}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    assert copied.json()["dropped_tools"] == ["REMOVED_TOOL"]
    assert [row["tool_key"] for row in copied.json()["tools"]] == ["CALC"]


def test_duplicate_forces_the_restricted_engine(client: TestClient) -> None:
    enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        source, _version = create_persona(
            session,
            scope="system",
            name="Sandbox seed",
            prompt="Seed overlay",
            template_engine="jinja_sandboxed",
        )
        source_id = source.id
    copied = client.post(f"/api/v1/personas/{source_id}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    assert copied.json()["current_version"]["template_engine"] == "restricted"


def test_locales_tools_skills_and_preview(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json=persona_body(name="Editor")).json()
    persona_id = created["id"]

    locales = client.put(
        f"/api/v1/personas/{persona_id}/locales",
        json=[{"locale": "de", "name": "Mein Tutor", "language_notes": "Kurz."}],
    )
    assert locales.status_code == 200, locales.text
    assert locales.json()[0]["revision"] == 1
    localized_prompt = client.put(
        f"/api/v1/personas/{persona_id}/locales",
        json=[{"locale": "fr", "name": "Tuteur", "prompt_template": "bonjour"}],
    )
    assert localized_prompt.status_code == 422
    assert localized_prompt.json()["detail"]["code"] == "localized_prompt_unsupported"

    tools = client.put(
        f"/api/v1/personas/{persona_id}/tools",
        json={"rules": [{"tool_key": "READ", "mode": "allow"}]},
    )
    assert tools.status_code == 200, tools.text
    assert tools.json()["tools"][0]["tool_key"] == "READ"
    bad_tool = client.put(
        f"/api/v1/personas/{persona_id}/tools",
        json={"rules": [{"tool_key": "NOPE", "mode": "allow"}]},
    )
    assert bad_tool.status_code == 422
    assert bad_tool.json()["detail"]["code"] == "tool_unavailable"

    unsupported = client.put(
        f"/api/v1/personas/{persona_id}/skills",
        json={"skills": [{"skill_key": "chat.answer", "activation": "available"}]},
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["detail"]["code"] == "activation_unsupported"
    protected = client.put(
        f"/api/v1/personas/{persona_id}/skills",
        json={"skills": [{"skill_key": "chat.answer", "activation": "off"}]},
    )
    assert protected.status_code == 422
    assert protected.json()["detail"]["code"] == "task_skill_protected"

    preview = client.post(
        f"/api/v1/personas/{persona_id}/preview",
        json={"sample": {"user": {"display_name": "Ada"}}},
    )
    assert preview.status_code == 200, preview.text
    assert "Ada" in preview.json()["rendered_persona_layer"]
    unknown = client.post(
        f"/api/v1/personas/{persona_id}/preview",
        json={
            "sample": {},
            "prompt_template": "Hi {{now}}",
            "variables_schema": {},
        },
    )
    assert unknown.status_code == 200
    assert unknown.json()["error"] == "unknown_variable"


def test_defaults_and_system_lock(client: TestClient) -> None:
    enable(client)
    mine = client.post("/api/v1/personas", json=persona_body(name="Default me")).json()
    set_default = client.put("/api/v1/personas/default", json={"persona_id": mine["id"]})
    assert set_default.status_code == 200, set_default.text
    current = client.get("/api/v1/personas/default").json()
    assert current["scope"] == "user"
    assert current["persona_id"] == mine["id"]

    locked = client.put("/api/v1/admin/personas/default/lock", json={"locked": True})
    assert locked.status_code == 200, locked.text
    blocked = client.put(
        "/api/v1/personas/default",
        json={"persona_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "default_locked"
    unlocked = client.put("/api/v1/admin/personas/default/lock", json={"locked": False})
    assert unlocked.status_code == 200


def test_admin_create_publish_archive_versions_diff_restore(client: TestClient) -> None:
    api = "/api/v1/admin/personas"
    created = client.post(
        api,
        json={
            "name": "Instance tutor",
            "description": "Admin owned",
            "prompt_template": "System overlay v1",
            "status": "draft",
        },
    )
    assert created.status_code == 201, created.text
    persona = created.json()
    assert persona["scope"] == "system"
    assert persona["status"] == "draft"
    drafts = client.get(api, params={"status": "draft"})
    assert drafts.status_code == 200, drafts.text
    assert persona["id"] in {row["id"] for row in drafts.json()}

    versions = client.get(f"{api}/{persona['id']}/versions")
    assert versions.status_code == 200
    assert [row["version"] for row in versions.json()] == [1]
    diff = client.get(f"{api}/{persona['id']}/versions/1/diff")
    assert diff.status_code == 200, diff.text
    diff_hash = diff.json()["diff_hash"]
    published = client.post(
        f"{api}/{persona['id']}/publish",
        json={"change_note": "First publish", "confirm_diff_hash": diff_hash},
    )
    assert published.status_code == 200, published.text
    assert published.json()["version"] == 1

    patched = client.patch(
        f"{api}/{persona['id']}",
        json={"prompt_template": "System overlay v2"},
    )
    assert patched.status_code == 200, patched.text
    versions = client.get(f"{api}/{persona['id']}/versions").json()
    assert [row["version"] for row in versions] == [2, 1]
    diff = client.get(f"{api}/{persona['id']}/versions/2/diff").json()
    stale = client.post(
        f"{api}/{persona['id']}/publish",
        json={"change_note": "Stale", "confirm_diff_hash": "stale"},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "diff_changed"
    published_v2 = client.post(
        f"{api}/{persona['id']}/publish",
        json={"change_note": "v2", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert published_v2.status_code == 200
    detail = client.get(f"{api}/{persona['id']}").json()
    assert detail["current_version"]["version"] == 2

    archived = client.post(f"{api}/{persona['id']}/archive")
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"

    restored = client.post(f"{api}/{persona['id']}/versions/1/restore")
    assert restored.status_code == 201, restored.text
    assert restored.json()["version"] == 3
    assert restored.json()["is_current"] is True
    assert restored.json()["published_at"] is not None

    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        actions = {
            row.action
            for row in session.scalars(
                select(AuditEvent).where(AuditEvent.action.like("persona.%"))
            )
        }
    assert {
        "persona.create",
        "persona.update",
        "persona.publish",
        "persona.archive",
        "persona.version.restore",
    } <= actions


def test_admin_move_to_draft_clears_the_pointer_and_audits(client: TestClient) -> None:
    api = "/api/v1/admin/personas"
    created = client.post(
        api,
        json={"name": "Draftable instance", "prompt_template": "published v1"},
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]

    # A never-published draft has nothing to copy.
    empty = client.post(f"{api}/{persona_id}/draft")
    assert empty.status_code == 409, empty.text
    assert empty.json()["detail"]["code"] == "no_published_version"

    diff = client.get(f"{api}/{persona_id}/versions/1/diff").json()
    published = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert published.status_code == 200, published.text

    moved = client.post(f"{api}/{persona_id}/draft")
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["status"] == "draft"
    assert body["current_version"] is None
    assert [row["version"] for row in body["versions"]] == [2, 1]
    assert body["versions"][0]["is_current"] is False
    assert body["versions"][0]["published_at"] is None
    assert body["versions"][1]["published_at"] is not None

    again = client.post(f"{api}/{persona_id}/draft")
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "no_published_version"

    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        rows = list(session.scalars(select(AuditEvent).where(AuditEvent.action == "persona.draft")))
    assert any(persona_id in (row.resource or "") for row in rows)
    assert all("published v1" not in (row.resource or "") for row in rows)


def test_non_admin_is_403_on_admin_routes(client: TestClient) -> None:
    enable(client)
    other = other_user_client(client)
    assert other.get("/api/v1/admin/personas").status_code == 403
    assert other.post("/api/v1/admin/personas", json=persona_body()).status_code == 403


def test_admin_create_rejects_provider_and_private_scope(client: TestClient) -> None:
    enable(client)
    assert (
        client.post(
            "/api/v1/admin/personas", json={**persona_body(), "provider": "openai"}
        ).status_code
        == 422
    )
    assert (
        client.post("/api/v1/admin/personas", json={**persona_body(), "scope": "user"}).status_code
        == 422
    )


def test_bootstrap_flag_off_and_on(client: TestClient) -> None:
    off = client.get("/api/v1/personas/bootstrap")
    assert off.status_code == 200
    assert off.json()["enabled"] is False
    enable(client)
    on = client.get("/api/v1/personas/bootstrap")
    assert on.status_code == 200
    payload = on.json()
    assert payload["enabled"] is True
    assert payload["default"]["key"] == "study-tutor"
    assert payload["tool_catalog"]


def test_profile_rows_do_not_leak_across_profiles_of_one_user(client: TestClient) -> None:
    enable(client)
    created = client.post("/api/v1/personas", json=persona_body(name="Profile one")).json()
    app = client.app
    assert isinstance(app, FastAPI)
    # A second profile for the same user must not see profile one's rows.
    cookie, csrf, first_profile = mint_session(app, email="session@study.local")
    from app.domain.models import Profile
    from app.services.platform.profiles import create_profile

    with app.state.session_factory() as session:
        first = session.get(Profile, first_profile)
        assert first is not None
        second_profile = create_profile(session, first.user_id, "Second profile").id
        session.commit()
    second = TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": second_profile},
    )
    assert second.get(f"/api/v1/personas/{created['id']}").status_code == 404
    assert created["id"] not in {row["id"] for row in second.get("/api/v1/personas").json()}


def test_erasure_of_a_profile_removes_private_personas(client: TestClient) -> None:
    enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        user, profile = create_user_profile(session, email="erase@study.local")
        persona, _version = create_persona(
            session,
            scope="user",
            user_id=user.id,
            profile_id=profile.id,
            name="Erase me",
        )
        persona_id = persona.id
        session.delete(profile)
        session.commit()
    with app.state.session_factory() as session:
        from app.domain.models import AiPersona

        assert session.get(AiPersona, persona_id) is None
