"""Persona media upload/store/serve/reclaim coverage."""

from __future__ import annotations

import base64
import io
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest
from conftest import AnonymousTestClient, grant_step_up, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import create_persona, enable_personas
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import (
    AiPersona,
    AiPersonaDraft,
    AiPersonaMediaAsset,
    Blob,
    InstanceSetting,
    Profile,
)
from app.services.platform.backup import read_archive
from app.services.platform.persona_media import (
    reclaim_persona_assets,
    sweep_unreferenced_persona_assets,
)


def _image(
    kind: str = "png",
    *,
    size: tuple[int, int] = (16, 16),
    color: tuple[int, int, int] = (30, 90, 160),
    exif: bytes | None = None,
) -> bytes:
    fmt = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}[kind]
    buffer = io.BytesIO()
    kwargs: dict[str, Any] = {}
    if exif is not None:
        kwargs["exif"] = exif
    Image.new("RGB", size, color).save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def _animated(kind: str = "png") -> bytes:
    buffer = io.BytesIO()
    fmt = {"png": "PNG", "webp": "WEBP"}[kind]
    first = Image.new("RGB", (8, 8), (255, 0, 0))
    second = Image.new("RGB", (8, 8), (0, 255, 0))
    first.save(buffer, format=fmt, save_all=True, append_images=[second], duration=50)
    return buffer.getvalue()


def _data_url(kind: str, data: bytes) -> str:
    return f"data:image/{kind};base64,{base64.b64encode(data).decode()}"


def _enable(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def _peer(client: TestClient, email: str | None = None) -> tuple[TestClient, str]:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(
        app, email=email or f"media-peer-{uuid4().hex[:8]}@study.local", is_admin=False
    )
    return (
        TestClient(
            app,
            headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
        ),
        profile,
    )


def _admin_peer(client: TestClient, email: str | None = None) -> tuple[TestClient, str]:
    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, profile = mint_session(
        app,
        email=email or f"media-admin-{uuid4().hex[:8]}@study.local",
        is_admin=True,
        family=True,
    )
    grant_step_up(app, cookie, ("persona_admin",))
    return (
        TestClient(
            app,
            headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
        ),
        profile,
    )


def _upload(
    client: TestClient,
    data: bytes,
    *,
    kind: str = "avatar",
    filename: str = "image.png",
    content_type: str = "image/png",
) -> Any:
    return client.post(
        "/api/v1/personas/media",
        params={"kind": kind},
        files={"file": (filename, data, content_type)},
    )


def _publish(client: TestClient, persona_id: str, api: str = "/api/v1/admin/personas") -> Any:
    diff = client.get(f"{api}/{persona_id}/versions/1/diff").json()
    return client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
    )


def test_upload_serves_asset_and_thumbnail_with_cache_headers_and_authz(
    client: TestClient,
) -> None:
    _enable(client)
    uploaded = _upload(client, _image("png", size=(320, 200)))
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    assert set(body) == {
        "asset_id",
        "kind",
        "url",
        "thumb_url",
        "width",
        "height",
        "bytes",
        "content_type",
        "sha256",
    }
    asset_id = body["asset_id"]
    assert len(asset_id) == 64
    assert body["sha256"] == asset_id
    assert body["kind"] == "avatar"
    assert body["url"] == f"/api/v1/personas/media/{asset_id}"
    assert body["thumb_url"] == f"/api/v1/personas/media/{asset_id}/thumb"
    assert body["width"] == 320 and body["height"] == 200
    assert body["content_type"] == "image/png"

    served = client.get(body["url"])
    assert served.status_code == 200, served.text
    assert served.headers["content-type"] == "image/png"
    assert served.headers["content-disposition"] == "inline"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"] == "private, max-age=31536000, immutable"
    etag = served.headers["etag"]
    assert etag
    cached = client.get(body["url"], headers={"If-None-Match": etag})
    assert cached.status_code == 304

    thumb = client.get(body["thumb_url"])
    assert thumb.status_code == 200
    with Image.open(io.BytesIO(thumb.content)) as image:
        assert max(image.size) <= 128

    peer, _profile = _peer(client)
    assert peer.get(body["url"]).status_code == 404
    assert peer.get(body["thumb_url"]).status_code == 404
    reused = peer.post(
        "/api/v1/personas",
        json={
            "name": "Foreign media",
            "prompt_template": "Hi",
            "avatar": {"asset_id": asset_id},
        },
    )
    assert reused.status_code == 422
    assert reused.json()["detail"]["code"] == "media_asset_not_found"

    assert client.get(f"/api/v1/personas/media/{'0' * 64}").status_code == 404
    assert client.get("/api/v1/personas/media/not-a-sha").status_code == 404


def test_upload_rejects_oversize_and_chunked_body_cap(client: TestClient) -> None:
    _enable(client)
    oversized = _upload(client, b"x" * (5 * 1024 * 1024 + 1))
    assert oversized.status_code == 413, oversized.text
    assert oversized.json()["detail"]["code"] == "payload_too_large"

    boundary = "----persona-media-boundary"
    prefix = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="big.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode()
    suffix = f"\r\n--{boundary}--\r\n".encode()
    payload = prefix + (b"x" * (5 * 1024 * 1024 + 70 * 1024)) + suffix

    def chunks() -> Any:
        for index in range(0, len(payload), 64 * 1024):
            yield payload[index : index + 64 * 1024]

    chunked = client.post(
        "/api/v1/personas/media?kind=avatar",
        content=chunks(),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert chunked.status_code == 413, chunked.text


def test_upload_rejects_unsupported_animated_bomb_and_strips_exif(
    client: TestClient,
) -> None:
    _enable(client)
    for data, name, mime in (
        (b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "x.svg", "image/svg+xml"),
        (b"GIF89a\x01\x00\x01\x00\x00\x00\x00;", "x.gif", "image/gif"),
        (b"not an image", "x.png", "image/png"),
    ):
        response = _upload(client, data, filename=name, content_type=mime)
        assert response.status_code == 415, (name, response.text)
        assert response.json()["detail"]["code"] == "unsupported_media_type"

    for kind in ("png", "webp"):
        response = _upload(client, _animated(kind))
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "invalid_media"

    bomb = _upload(client, _image("png", size=(5000, 2)))
    assert bomb.status_code == 422
    truncated = _upload(client, _image("png")[:-20])
    assert truncated.status_code == 422

    exif = Image.Exif()
    exif[0x010F] = "SecretCameraMaker"
    exif[0x0112] = 6
    raw = _image("jpeg", size=(200, 100), exif=exif.tobytes())
    uploaded = _upload(client, raw, filename="photo.jpg", content_type="image/jpeg")
    assert uploaded.status_code == 201, uploaded.text
    served = client.get(uploaded.json()["url"])
    assert served.status_code == 200
    assert b"SecretCameraMaker" not in served.content
    with Image.open(io.BytesIO(served.content)) as image:
        assert image.size == (100, 200)
        assert len(image.getexif()) == 0

    avatar = _upload(client, _image("png", size=(1200, 400)))
    assert avatar.status_code == 201
    assert avatar.json()["width"] == 512
    assert avatar.json()["height"] == 171
    avatar_thumb = client.get(avatar.json()["thumb_url"])
    with Image.open(io.BytesIO(avatar_thumb.content)) as image:
        assert max(image.size) <= 128

    tag = _upload(client, _image("png", size=(300, 300)), kind="tag")
    assert tag.status_code == 201
    assert tag.json()["width"] == 128 and tag.json()["height"] == 128
    tag_thumb = client.get(tag.json()["thumb_url"])
    with Image.open(io.BytesIO(tag_thumb.content)) as image:
        assert max(image.size) <= 64


def test_upload_kill_switch_keeps_assets_readable_and_data_url_writes(
    client: TestClient,
) -> None:
    _enable(client)
    uploaded = _upload(client, _image("png"))
    assert uploaded.status_code == 201
    asset_url = uploaded.json()["url"]
    asset_id = uploaded.json()["asset_id"]

    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        row = session.get(InstanceSetting, "ai.personas_media_upload_enabled")
        if row is None:
            session.add(InstanceSetting(key="ai.personas_media_upload_enabled", value="false"))
        else:
            row.value = "false"
        session.commit()

    disabled = _upload(client, _image("png", color=(1, 2, 3)))
    assert disabled.status_code == 503, disabled.text
    assert disabled.json()["detail"]["code"] == "media_upload_disabled"
    assert client.get(asset_url).status_code == 200
    data_persona = client.post(
        "/api/v1/personas",
        json={
            "name": "Inline media survives",
            "prompt_template": "Hi",
            "avatar": {"data_url": _data_url("png", _image("png"))},
        },
    )
    assert data_persona.status_code == 201, data_persona.text
    ref_persona = client.post(
        "/api/v1/personas",
        json={
            "name": "Asset ref disabled",
            "prompt_template": "Hi",
            "avatar": {"asset_id": asset_id},
        },
    )
    assert ref_persona.status_code == 503
    assert ref_persona.json()["detail"]["code"] == "media_upload_disabled"


def test_upload_route_is_rate_limited(client: TestClient) -> None:
    _enable(client)
    statuses = [_upload(client, _image("png")).status_code for _ in range(11)]
    assert statuses[:10] == [201] * 10, statuses
    assert statuses[10] == 429, statuses


def test_persona_asset_refs_list_detail_bootstrap_validation_update_and_duplicate(
    client: TestClient,
) -> None:
    _enable(client)
    avatar = _upload(client, _image("png", color=(10, 20, 30))).json()
    tag = _upload(client, _image("png", color=(40, 50, 60)), kind="tag").json()
    body = {
        "name": "Asset persona",
        "prompt_template": "Hi",
        "avatar": {"asset_id": avatar["asset_id"]},
        "tags": [{"label": "Study", "asset_id": tag["asset_id"], "url": tag["url"]}],
    }
    created = client.post("/api/v1/personas", json=body)
    assert created.status_code == 201, created.text
    persona = created.json()
    assert persona["avatar"] == {
        "asset_id": avatar["asset_id"],
        "url": avatar["url"],
    }
    assert "data_url" not in persona["avatar"]
    assert persona["tags"] == [
        {
            "label": "Study",
            "asset_id": tag["asset_id"],
            "url": tag["url"],
        }
    ]
    assert "image_url" not in persona["tags"][0]

    for bad_avatar in (
        {"asset_id": avatar["asset_id"], "url": "https://example.test/x.png"},
        {"asset_id": avatar["asset_id"], "url": f"/api/v1/personas/media/{tag['asset_id']}"},
        {"asset_id": avatar["asset_id"], "url": f"{avatar['url']}?x=1"},
        {"asset_id": avatar["asset_id"], "url": f"{avatar['url']}/../x"},
        {"asset_id": "a" * 63},
        {"asset_id": "A" * 64},
        {"url": avatar["url"]},
        {"asset_id": tag["asset_id"]},
        {"asset_id": avatar["asset_id"], "data_url": _data_url("png", _image("png"))},
    ):
        response = client.patch(f"/api/v1/personas/{persona['id']}", json={"avatar": bad_avatar})
        assert response.status_code == 422, (bad_avatar, response.text)

    listed = next(
        entry for entry in client.get("/api/v1/personas").json() if entry["id"] == persona["id"]
    )
    assert listed["avatar"] == {
        "asset_id": avatar["asset_id"],
        "url": f"/api/v1/personas/media/{avatar['asset_id']}/thumb",
    }
    assert listed["tags"][0]["url"] == f"/api/v1/personas/media/{tag['asset_id']}/thumb"
    boot = client.get("/api/v1/personas/bootstrap").json()
    boot_row = next(entry for entry in boot["personas"] if entry["id"] == persona["id"])
    assert boot_row["avatar"]["url"].endswith("/thumb")
    detail = client.get(f"/api/v1/personas/{persona['id']}").json()
    assert detail["avatar"]["url"] == avatar["url"]

    replacement = _upload(client, _image("png", color=(200, 10, 10))).json()
    replaced = client.patch(
        f"/api/v1/personas/{persona['id']}",
        json={"avatar": {"asset_id": replacement["asset_id"]}},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["avatar"]["asset_id"] == replacement["asset_id"]
    assert client.get(avatar["url"]).status_code == 404
    assert client.get(replacement["url"]).status_code == 200

    copied = client.post(f"/api/v1/personas/{persona['id']}/duplicate", json={})
    assert copied.status_code == 201, copied.text
    copy_id = copied.json()["id"]
    assert copied.json()["avatar"]["asset_id"] == replacement["asset_id"]
    assert client.delete(f"/api/v1/personas/{persona['id']}").status_code == 204
    assert client.get(replacement["url"]).status_code == 200
    assert client.delete(f"/api/v1/personas/{copy_id}").status_code == 204
    assert client.get(replacement["url"]).status_code == 404
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        assert (
            session.scalars(
                select(AiPersonaMediaAsset).where(
                    AiPersonaMediaAsset.asset_id == replacement["asset_id"]
                )
            ).first()
            is None
        )
        assert session.get(Blob, replacement["asset_id"]) is None


def test_admin_draft_publish_archive_peer_visibility_and_reclamation(
    client: TestClient,
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    first = _upload(client, _image("png", color=(1, 2, 3))).json()
    created = client.post(
        api,
        json={
            "name": "Instance media",
            "prompt_template": "Hi",
            "avatar": {"asset_id": first["asset_id"]},
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    peer, _profile = _peer(client)
    assert all(row["id"] != persona_id for row in peer.get("/api/v1/personas").json())

    published = _publish(client, persona_id)
    assert published.status_code == 200, published.text
    peer_list = peer.get("/api/v1/personas").json()
    peer_row = next(row for row in peer_list if row["id"] == persona_id)
    assert peer_row["avatar"] == {
        "asset_id": first["asset_id"],
        "url": f"/api/v1/personas/media/{first['asset_id']}/thumb",
    }
    assert peer.get(first["url"]).status_code == 200
    assert peer.get(first["thumb_url"]).status_code == 200

    staged = _upload(client, _image("png", color=(9, 8, 7))).json()
    patched = client.patch(
        f"{api}/{persona_id}",
        json={"avatar": {"asset_id": staged["asset_id"]}},
    )
    assert patched.status_code == 200, patched.text
    assert peer.get(first["url"]).status_code == 200
    discarded = client.post(f"{api}/{persona_id}/draft/discard")
    assert discarded.status_code == 200
    assert client.get(staged["url"]).status_code == 404

    second = _upload(client, _image("png", color=(50, 60, 70))).json()
    assert (
        client.patch(
            f"{api}/{persona_id}", json={"avatar": {"asset_id": second["asset_id"]}}
        ).status_code
        == 200
    )
    assert _publish(client, persona_id).status_code == 200
    assert client.get(first["url"]).status_code == 404
    assert peer.get(second["url"]).status_code == 200
    peer_row = next(row for row in peer.get("/api/v1/personas").json() if row["id"] == persona_id)
    assert peer_row["avatar"]["asset_id"] == second["asset_id"]

    archived = client.post(f"{api}/{persona_id}/archive")
    assert archived.status_code == 200, archived.text
    assert archived.json()["avatar"] is None
    assert archived.json()["tags"] == []
    assert client.get(second["url"]).status_code == 404
    assert peer.get(second["url"]).status_code == 404


def test_asset_backup_restore_and_profile_erasure(
    client: TestClient,
) -> None:
    _enable(client)
    uploaded = _upload(client, _image("png", color=(77, 88, 99))).json()
    persona = client.post(
        "/api/v1/personas",
        json={
            "name": "Backup media",
            "prompt_template": "Hi",
            "avatar": {"asset_id": uploaded["asset_id"]},
        },
    ).json()

    exported = client.get("/api/v1/backup/export")
    assert exported.status_code == 200, exported.text
    _database, blobs = read_archive(exported.content)
    asset_id = uploaded["asset_id"]
    key = f"{asset_id[:2]}/{asset_id[2:4]}/{asset_id}"
    assert key in blobs
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert f"blobs/{key}" in archive.namelist()

    assert client.delete(f"/api/v1/personas/{persona['id']}").status_code == 204
    assert client.get(uploaded["url"]).status_code == 404
    restored = client.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", exported.content, "application/zip")},
    )
    assert restored.status_code == 200, restored.text
    application = cast(Any, client.app)
    cookie, csrf, profile = mint_session(application, "session@study.local")
    client.headers["Cookie"] = cookie
    client.headers["X-CSRF-Token"] = csrf
    client.headers["X-Profile-Id"] = profile
    cast(Any, client).session_cookie = cookie
    assert client.get(uploaded["url"]).status_code == 200

    app = client.app
    assert isinstance(app, FastAPI)
    cookie, csrf, default_profile = mint_session(
        app, email=f"erase-{uuid4().hex[:8]}@study.local", is_admin=False
    )
    owner = TestClient(
        app,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
            "X-Profile-Id": default_profile,
        },
    )
    second = owner.post("/api/v1/profiles", json={"name": "Second"})
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]
    scoped = TestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": second_id},
    )
    with app.state.session_factory() as session:
        enable_personas(session)
    scoped_upload = _upload(scoped, _image("png", color=(5, 6, 7))).json()
    created = scoped.post(
        "/api/v1/personas",
        json={
            "name": "Erase media",
            "prompt_template": "Hi",
            "avatar": {"asset_id": scoped_upload["asset_id"]},
        },
    )
    assert created.status_code == 201, created.text
    assert scoped.delete(f"/api/v1/profiles/{second_id}").status_code == 204
    assert scoped.get(scoped_upload["url"]).status_code == 404
    assert not app.state.blobs.has(scoped_upload["asset_id"])


def test_account_erasure_reclaims_persona_media(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)
    email = f"goner-{uuid4().hex[:8]}@study.local"
    password = "goner-password-1"
    account = AnonymousTestClient(app)
    registered = account.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert registered.status_code == 201, registered.text
    profiles = account.get("/api/v1/profiles")
    assert profiles.status_code == 200, profiles.text
    profile_id = profiles.json()[0]["id"]
    jar_token = account.cookies.get("sa_csrf")
    headers = {
        "X-Profile-Id": profile_id,
        "X-CSRF-Token": str(jar_token or ""),
    }
    account.headers.update(headers)
    uploaded = _upload(account, _image("png", color=(12, 13, 14))).json()
    created = account.post(
        "/api/v1/personas",
        json={
            "name": "Account media",
            "prompt_template": "Hi",
            "avatar": {"asset_id": uploaded["asset_id"]},
        },
    )
    assert created.status_code == 201, created.text
    assert app.state.blobs.has(uploaded["asset_id"])
    deleted = account.request(
        "DELETE",
        "/api/v1/me",
        json={"password": password},
        headers={"X-CSRF-Token": str(jar_token or "")},
    )
    assert deleted.status_code == 204, deleted.text
    assert not app.state.blobs.has(uploaded["asset_id"])
    with app.state.session_factory() as session:
        assert session.get(Blob, uploaded["asset_id"]) is None


def test_account_erasure_keeps_other_owners_shared_asset_references(
    client: TestClient,
) -> None:
    _enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    avatar_bytes = _image("png", color=(22, 33, 44))
    tag_bytes = _image("png", color=(55, 66, 77))
    owner_a, profile_a = _peer(client, email=f"shared-media-a-{uuid4().hex[:8]}@study.local")
    owner_b, profile_b = _peer(client, email=f"shared-media-b-{uuid4().hex[:8]}@study.local")
    avatar_a = _upload(owner_a, avatar_bytes).json()
    tag_a = _upload(owner_a, tag_bytes, kind="tag").json()
    avatar_b = _upload(owner_b, avatar_bytes).json()
    tag_b = _upload(owner_b, tag_bytes, kind="tag").json()
    assert avatar_a["asset_id"] == avatar_b["asset_id"]
    assert tag_a["asset_id"] == tag_b["asset_id"]

    def create_owned(
        owner: TestClient, *, name: str, avatar_id: str, tag_id: str, tag_url: str
    ) -> dict[str, Any]:
        response = owner.post(
            "/api/v1/personas",
            json={
                "name": name,
                "prompt_template": "Hi",
                "avatar": {"asset_id": avatar_id},
                "tags": [
                    {
                        "label": "Study",
                        "asset_id": tag_id,
                        "url": tag_url,
                    }
                ],
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    persona_a = create_owned(
        owner_a,
        name="Shared erasure A",
        avatar_id=avatar_a["asset_id"],
        tag_id=tag_a["asset_id"],
        tag_url=tag_a["url"],
    )
    persona_b = create_owned(
        owner_b,
        name="Shared erasure B",
        avatar_id=avatar_b["asset_id"],
        tag_id=tag_b["asset_id"],
        tag_url=tag_b["url"],
    )
    with app.state.session_factory() as session:
        profile_a_row = session.get(Profile, profile_a)
        profile_b_row = session.get(Profile, profile_b)
        assert profile_a_row is not None and profile_b_row is not None
        user_a_id = str(profile_a_row.user_id)
        user_b_id = str(profile_b_row.user_id)
        session.add(
            AiPersonaDraft(
                persona_id=persona_b["id"],
                name="Shared draft B",
                name_normalized="shared draft b",
                avatar={"asset_id": avatar_b["asset_id"]},
                tags=[{"label": "Study", "asset_id": tag_b["asset_id"]}],
            )
        )
        system_persona, _version = create_persona(
            session, scope="system", name="Shared system media"
        )
        system_persona.avatar = {"asset_id": avatar_b["asset_id"]}
        system_persona.tags = [{"label": "Study", "asset_id": tag_b["asset_id"]}]
        session.commit()
        system_persona_id = str(system_persona.id)

    app.state.auth.users.delete(user_a_id)  # type: ignore[attr-defined]

    detail = owner_b.get(f"/api/v1/personas/{persona_b['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["avatar"]["asset_id"] == avatar_b["asset_id"]
    assert detail.json()["tags"][0]["asset_id"] == tag_b["asset_id"]
    assert owner_b.get(avatar_b["url"]).status_code == 200
    assert owner_b.get(tag_b["url"]).status_code == 200
    with app.state.session_factory() as session:
        assert session.scalars(select(AiPersona).where(AiPersona.user_id == user_a_id)).all() == []
        assert (
            session.scalars(
                select(AiPersonaMediaAsset).where(AiPersonaMediaAsset.owner_user_id == user_a_id)
            ).all()
            == []
        )
        b_assets = session.scalars(
            select(AiPersonaMediaAsset).where(AiPersonaMediaAsset.owner_user_id == user_b_id)
        ).all()
        assert sorted(row.asset_id for row in b_assets) == sorted(
            [avatar_b["asset_id"], tag_b["asset_id"]]
        )
        b_persona = session.get(AiPersona, persona_b["id"])
        assert b_persona is not None
        assert b_persona.avatar is not None
        assert b_persona.avatar["asset_id"] == avatar_b["asset_id"]
        assert b_persona.tags[0]["asset_id"] == tag_b["asset_id"]
        draft_b = session.scalar(
            select(AiPersonaDraft).where(AiPersonaDraft.persona_id == persona_b["id"])
        )
        assert draft_b is not None
        assert draft_b.avatar == {"asset_id": avatar_b["asset_id"]}
        assert draft_b.tags == [{"label": "Study", "asset_id": tag_b["asset_id"]}]
        system = session.get(AiPersona, system_persona_id)
        assert system is not None
        assert system.avatar == {"asset_id": avatar_b["asset_id"]}
        assert system.tags == [{"label": "Study", "asset_id": tag_b["asset_id"]}]
        for asset_id in (avatar_b["asset_id"], tag_b["asset_id"]):
            assert session.get(Blob, asset_id) is not None
            assert app.state.blobs.has(asset_id)
    assert persona_a["id"] != persona_b["id"]


def test_media_get_skips_profile_header_but_writes_stay_profile_bound(
    client: TestClient,
) -> None:
    _enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    uploaded = _upload(client, _image("png", color=(31, 64, 97))).json()
    asset_url = uploaded["url"]
    thumb_url = uploaded["thumb_url"]

    # Browser <img> subresources carry only the session cookie.
    owner_cookie = client.headers["Cookie"]
    owner_nav = AnonymousTestClient(app, headers={"Cookie": owner_cookie})
    assert owner_nav.get(asset_url).status_code == 200
    assert owner_nav.get(thumb_url).status_code == 200

    peer, peer_profile = _peer(client)
    peer_nav = AnonymousTestClient(app, headers={"Cookie": peer.headers["Cookie"]})
    assert peer_nav.get(asset_url).status_code == 404
    assert peer_nav.get(thumb_url).status_code == 404

    # Reading after removing the header still works.
    client.headers.pop("X-Profile-Id", None)
    assert client.get(asset_url).status_code == 200
    assert client.get(thumb_url).status_code == 200

    # Upload writes stay profile-bound: header-less POST is 400 in web mode and
    # a foreign profile header is 403 (never silently bound to a default).
    blocked = _upload(client, _image("png", color=(41, 74, 107)))
    assert blocked.status_code == 400, blocked.text
    assert blocked.json()["detail"] == "X-Profile-Id required"

    client.headers["X-Profile-Id"] = peer_profile
    foreign = _upload(client, _image("png", color=(51, 84, 117)))
    assert foreign.status_code == 403, foreign.text
    assert foreign.json()["detail"] == "profile not allowed"


def test_desktop_shell_cookie_still_required_for_upload_but_not_media_get(
    desktop_client: TestClient,
) -> None:
    _enable(desktop_client)
    app = desktop_client.app
    assert isinstance(app, FastAPI)
    uploaded = _upload(desktop_client, _image("png", color=(61, 94, 127))).json()

    desktop_any = cast(Any, desktop_client)
    session_cookie = desktop_any.session_cookie
    profile = desktop_client.headers["X-Profile-Id"]
    csrf = desktop_client.headers["X-CSRF-Token"]
    nav = AnonymousTestClient(app, headers={"Cookie": session_cookie})
    assert nav.get(uploaded["url"]).status_code == 200
    assert nav.get(uploaded["thumb_url"]).status_code == 200

    no_shell = AnonymousTestClient(
        app,
        headers={
            "Cookie": session_cookie,
            "X-Profile-Id": profile,
            "X-CSRF-Token": csrf,
        },
    )
    blocked = _upload(no_shell, _image("png", color=(71, 104, 137)))
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["detail"] == "invalid shell session"


def test_second_admin_reads_and_saves_draft_only_asset(client: TestClient) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    asset = _upload(client, _image("png", color=(81, 114, 147))).json()
    created = client.post(api, json={"name": "Shared draft media", "prompt_template": "Hi"})
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    staged = client.patch(
        f"{api}/{persona_id}",
        json={
            "avatar": {"asset_id": asset["asset_id"], "url": asset["url"]},
            "expected_revision": 0,
        },
    )
    assert staged.status_code == 200, staged.text

    admin_b, _profile = _admin_peer(client)
    assert admin_b.get(asset["url"]).status_code == 200
    assert admin_b.get(asset["thumb_url"]).status_code == 200
    seen = admin_b.get(f"{api}/{persona_id}")
    assert seen.status_code == 200, seen.text
    assert seen.json()["avatar"]["asset_id"] == asset["asset_id"]
    saved = admin_b.patch(
        f"{api}/{persona_id}",
        json={
            "name": "Shared draft media B",
            "avatar": {"asset_id": asset["asset_id"], "url": asset["url"]},
            "expected_revision": 1,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["avatar"]["asset_id"] == asset["asset_id"]

    non_admin, _profile = _peer(client)
    assert non_admin.get(asset["url"]).status_code == 404
    assert non_admin.get(asset["thumb_url"]).status_code == 404


def test_upload_rolls_back_created_blobs_on_audit_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    from app.api import personas

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit sink down")

    with monkeypatch.context() as scoped:
        scoped.setattr(personas, "record_persona_audit", boom)
        with pytest.raises(RuntimeError, match="audit sink down"):
            _upload(client, _image("png", color=(91, 124, 157)))
    with app.state.session_factory() as session:
        assert session.scalars(select(AiPersonaMediaAsset)).all() == []
        assert session.scalars(select(Blob)).all() == []
        assert app.state.blobs.known_shas(session) == set()


def test_upload_rolls_back_created_blobs_on_commit_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    real_commit = Session.commit
    failed = False

    def fail_media_commit(self: Session) -> None:
        nonlocal failed
        if not failed and any(
            isinstance(obj, AiPersonaMediaAsset) for obj in self.identity_map.values()
        ):
            failed = True
            raise RuntimeError("commit down")
        real_commit(self)

    with monkeypatch.context() as scoped:
        scoped.setattr(Session, "commit", fail_media_commit)
        with pytest.raises(RuntimeError, match="commit down"):
            _upload(client, _image("png", color=(101, 134, 167)))
    with app.state.session_factory() as session:
        assert session.scalars(select(AiPersonaMediaAsset)).all() == []
        assert session.scalars(select(Blob)).all() == []
        assert app.state.blobs.known_shas(session) == set()


def test_unreferenced_persona_assets_sweep_after_ttl(client: TestClient) -> None:
    _enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    old = _upload(client, _image("png", color=(111, 144, 177))).json()
    fresh = _upload(client, _image("png", color=(121, 154, 187))).json()
    referenced = _upload(client, _image("png", color=(131, 164, 197))).json()
    persona = client.post(
        "/api/v1/personas",
        json={
            "name": "Sweep keeper",
            "prompt_template": "Hi",
            "avatar": {"asset_id": referenced["asset_id"]},
        },
    )
    assert persona.status_code == 201, persona.text
    now = datetime.now(UTC)
    with app.state.session_factory() as session:
        for row in session.scalars(select(AiPersonaMediaAsset)):
            if row.asset_id == old["asset_id"]:
                row.created_at = now - timedelta(days=8)
            elif row.asset_id == fresh["asset_id"]:
                row.created_at = now - timedelta(hours=1)
            elif row.asset_id == referenced["asset_id"]:
                row.created_at = now - timedelta(days=8)
        session.commit()
    with app.state.session_factory() as session:
        removed = sweep_unreferenced_persona_assets(session, app.state.blobs)
    assert removed == 1
    assert client.get(old["url"]).status_code == 404
    assert not app.state.blobs.has(old["asset_id"])
    assert client.get(fresh["url"]).status_code == 200
    assert client.get(referenced["url"]).status_code == 200


def test_reclaim_with_owner_filter_never_deletes_another_owners_row(
    client: TestClient,
) -> None:
    _enable(client)
    app = client.app
    assert isinstance(app, FastAPI)
    image = _image("png", color=(141, 174, 207))
    owner_asset = _upload(client, image).json()
    peer, peer_profile = _peer(client)
    peer_asset = _upload(peer, image).json()
    assert owner_asset["asset_id"] == peer_asset["asset_id"]
    with app.state.session_factory() as session:
        peer_profile_row = session.get(Profile, peer_profile)
        assert peer_profile_row is not None
        peer_user_id = str(peer_profile_row.user_id)
        # An unrelated owner filter must not fall back to deleting all rows.
        removed = reclaim_persona_assets(
            session,
            app.state.blobs,
            {owner_asset["asset_id"]},
            owner_user_id=str(uuid4()),
        )
        assert removed == 0
        rows = list(
            session.scalars(
                select(AiPersonaMediaAsset).where(
                    AiPersonaMediaAsset.asset_id == owner_asset["asset_id"]
                )
            )
        )
        assert len(rows) == 2
        # The matching owner filter removes only that owner's row.
        removed = reclaim_persona_assets(
            session,
            app.state.blobs,
            {owner_asset["asset_id"]},
            owner_user_id=peer_user_id,
        )
        assert removed == 1
        remaining = list(
            session.scalars(
                select(AiPersonaMediaAsset).where(
                    AiPersonaMediaAsset.asset_id == owner_asset["asset_id"]
                )
            )
        )
        assert [str(row.owner_user_id) for row in remaining] != [peer_user_id]
        assert len(remaining) == 1
    assert client.get(owner_asset["url"]).status_code == 200
    assert peer.get(peer_asset["url"]).status_code == 404
