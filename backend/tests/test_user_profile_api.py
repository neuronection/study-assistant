"""`GET/PATCH /api/v1/me/profile` and avatar behaviour (plans 85/86).

Proves auth, the writable-field whitelist (now including `fullName`), full-name
bounds/audit, avatar validation/normalization/serving/reclaim, CSRF, the
missing-table fallback, and that the routes are user-scoped: no header, the
caller's own header, and a foreign `X-Profile-Id` all return the caller's own
envelope.
"""

from __future__ import annotations

import hashlib
import io
import struct
import zlib
from datetime import datetime
from typing import Any

import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from PIL import Image
from sqlalchemy import select, text

from app.auth.stores import StudyUserStore
from app.domain.models import AuditEvent, Blob, Course, Material, Profile, User, UserProfile
from app.services.platform.user_avatars import InvalidAvatar, normalize_avatar
from app.storage.blob_refs import find_orphan_blobs
from app.storage.object_storage import StorageError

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
        {"timezone": "GMT"},
        {"timezone": "EST"},
        {"timezone": "CET"},
        {"links": [{"kind": "github", "url": "ftp://github.com/alex", "label": ""}]},
        {"links": [{"kind": "github", "url": "not-a-url", "label": ""}]},
        {"links": [{"kind": "myspace", "url": "https://example.com", "label": ""}]},
        {"links": [{"kind": "other", "url": "https://example.com", "label": ""}] * 9},
        {"links": None},
        {"displayName": "x" * 161},
        {"fullName": "x" * 201},
        {"fullName": "Ada\x00Lovelace"},
        {"bio": "x" * 2001},
    ]
    for payload in cases:
        response = client.patch("/api/v1/me/profile", json=payload)
        assert response.status_code == 422, (payload, response.text)


def test_timezone_round_trip_and_legacy_alias_serializes_null(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    for zone in ("UTC", "America/New_York"):
        response = client.patch("/api/v1/me/profile", json={"timezone": zone})
        assert response.status_code == 200, (zone, response.text)
        assert response.json()["timezone"] == zone
        assert _profile(client)["timezone"] == zone

    user_id = _profile(client)["userId"]
    for legacy in ("GMT", "EST", "CET", "UTC+03:00", "Mars/Olympus"):
        with app.state.session_factory() as session:
            profile = session.get(UserProfile, user_id)
            assert profile is not None
            profile.timezone = legacy
            session.commit()
        assert _profile(client)["timezone"] is None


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
        patched = client.patch("/api/v1/me/profile", json={"bio": "foreign header ignored"})
        assert patched.status_code == 200, patched.text
        assert patched.json()["userId"] == own["userId"]
        assert patched.json()["bio"] == "foreign header ignored"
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

    user = StudyUserStore(factory).create(email="post-migration@study.local", password_hash=None)
    assert user.id
    StudyUserStore(factory).delete(user.id)
    assert StudyUserStore(factory).get(user.id) is None


# --- Full name (plan 86 Phase 2 / H6) ---------------------------------------


def test_full_name_patch_writes_identity_row_and_audits(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    before = _profile(client)

    response = client.patch("/api/v1/me/profile", json={"fullName": "  Ada Lovelace  "})
    assert response.status_code == 200, response.text
    document = response.json()
    assert document["fullName"] == "Ada Lovelace"
    assert document["updatedAt"] != before["updatedAt"]

    with app.state.session_factory() as session:
        from app.domain.models import User

        user = session.get(User, before["userId"])
        assert user is not None
        assert user.full_name == "Ada Lovelace"
        events = list(
            session.scalars(
                select(AuditEvent).where(AuditEvent.action == "user.profile_name_change")
            )
        )
        assert len(events) == 1
        event = events[0]
        assert event.resource == before["userId"]
        assert event.actor == before["userId"]
        assert "Ada" not in event.resource
        assert "Ada" not in event.actor
        assert "Ada" not in event.outcome


def test_full_name_empty_is_allowed_and_advances_updated_at(client: TestClient) -> None:
    client.patch("/api/v1/me/profile", json={"fullName": "Full Name"})
    before = _profile(client)
    response = client.patch("/api/v1/me/profile", json={"fullName": ""})
    assert response.status_code == 200, response.text
    assert response.json()["fullName"] == ""
    assert response.json()["updatedAt"] != before["updatedAt"]


def test_full_name_200_after_trim_is_accepted(client: TestClient) -> None:
    name = "x" * 200
    response = client.patch("/api/v1/me/profile", json={"fullName": f"  {name}  "})
    assert response.status_code == 200, response.text
    assert response.json()["fullName"] == name


def test_full_name_writes_only_the_callers_row(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    users = StudyUserStore(app.state.session_factory)
    other = users.create(email="other-name@study.local", password_hash=None)
    with app.state.session_factory() as session:
        from app.domain.models import User

        other_row = session.get(User, other.id)
        assert other_row is not None
        other_row.full_name = "Other Person"
        session.commit()

    client.patch("/api/v1/me/profile", json={"fullName": "Mine"})

    with app.state.session_factory() as session:
        from app.domain.models import User

        refreshed = session.get(User, other.id)
        assert refreshed is not None
        assert refreshed.full_name == "Other Person"


# --- Avatar (plan 86 Phase 1) -----------------------------------------------


def _image_bytes(
    fmt: str = "PNG",
    size: tuple[int, int] = (1200, 800),
    mode: str = "RGB",
) -> bytes:
    color: int | tuple[int, int, int] = 1 if mode == "1" else (24, 48, 96)
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def _bomb_png_header(width: int = 20000, height: int = 20000) -> bytes:
    """A PNG whose IHDR declares a decompression-bomb size."""
    buffer = io.BytesIO()
    Image.new("RGB", (1, 1)).save(buffer, format="PNG")
    data = bytearray(buffer.getvalue())
    # Signature (8) + IHDR length/type (8); width/height are the first 8 bytes
    # of IHDR data, followed by bit depth/colour/compression/filter/interlace.
    data[16:20] = struct.pack(">I", width)
    data[20:24] = struct.pack(">I", height)
    crc = zlib.crc32(bytes(data[12:29])) & 0xFFFFFFFF
    data[29:33] = struct.pack(">I", crc)
    return bytes(data)


def _put_avatar(
    client: TestClient, data: bytes, content_type: str = "application/octet-stream"
) -> Response:
    return client.put(
        "/api/v1/me/profile/avatar",
        content=data,
        headers={"Content-Type": content_type},
    )


def test_upload_normalizes_and_serves_inline(client: TestClient) -> None:
    response = _put_avatar(client, _image_bytes("PNG"), content_type="text/plain")
    assert response.status_code == 200, response.text
    url = response.json()["avatarUrl"]
    assert url is not None
    assert url.startswith("/api/v1/me/profile/avatar?v=")
    assert len(url.rsplit("=", 1)[1]) == 8

    served = client.get(url)
    assert served.status_code == 200, served.text
    assert served.headers["content-type"] == "image/png"
    assert served.headers["content-disposition"] == "inline"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"] == "private, max-age=300"
    assert "cookie" in served.headers["vary"].lower()
    assert served.headers["etag"]
    with Image.open(io.BytesIO(served.content)) as image:
        assert max(image.size) == 1024


def test_accepts_each_sniffed_format(client: TestClient) -> None:
    for fmt, mime in (("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
        response = _put_avatar(client, _image_bytes(fmt), content_type="image/png")
        assert response.status_code == 200, (fmt, response.text)
        served = client.get(response.json()["avatarUrl"])
        assert served.status_code == 200
        assert served.headers["content-type"] == mime


def test_spoofed_client_type_does_not_persist(client: TestClient) -> None:
    # A real JPEG labelled image/png is stored as image/jpeg (sniffed wins).
    response = _put_avatar(client, _image_bytes("JPEG"), content_type="image/png")
    assert response.status_code == 200, response.text
    served = client.get(response.json()["avatarUrl"])
    assert served.headers["content-type"] == "image/jpeg"


def test_non_image_bytes_are_415(client: TestClient) -> None:
    response = _put_avatar(client, b"GIF89a-not-an-avatar", content_type="image/png")
    assert response.status_code == 415, response.text


def test_body_over_2mb_is_413(client: TestClient) -> None:
    response = _put_avatar(client, b"x" * (2 * 1024 * 1024 + 1))
    assert response.status_code == 413, response.text


def test_undecodable_image_is_422(client: TestClient) -> None:
    response = _put_avatar(client, b"\x89PNG\r\n\x1a\n" + b"\x00" * 128)
    assert response.status_code == 422, response.text


def test_decompression_bomb_image_is_422_not_500(client: TestClient) -> None:
    bomb = _bomb_png_header()
    try:
        with Image.open(io.BytesIO(bomb)):
            pass
    except Image.DecompressionBombError:
        pass
    else:  # pragma: no cover - defensive: Pillow must raise the bomb error
        raise AssertionError("bomb header did not trigger Pillow's bomb guard")
    try:
        normalize_avatar(bomb)
    except InvalidAvatar as error:
        assert "decoded" in str(error)
    else:  # pragma: no cover - defensive: Pillow must raise the bomb error
        raise AssertionError("decompression-bomb image was accepted")
    response = _put_avatar(client, bomb)
    assert response.status_code == 422, response.text
    assert _profile(client)["avatarUrl"] is None


def test_oversized_dimension_is_422(client: TestClient) -> None:
    response = _put_avatar(client, _image_bytes("PNG", size=(5000, 1), mode="1"))
    assert response.status_code == 422, response.text


def test_animated_webp_is_422(client: TestClient) -> None:
    frames = [Image.new("RGB", (32, 32), color) for color in ((255, 0, 0), (0, 255, 0))]
    buffer = io.BytesIO()
    frames[0].save(buffer, format="WEBP", save_all=True, append_images=frames[1:], duration=50)
    response = _put_avatar(client, buffer.getvalue())
    assert response.status_code == 422, response.text


def test_truncated_image_is_422(client: TestClient) -> None:
    response = _put_avatar(client, _image_bytes("PNG")[:-40])
    assert response.status_code == 422, response.text


def test_exif_orientation_is_normalized_and_metadata_stripped(client: TestClient) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90° clockwise
    buffer = io.BytesIO()
    Image.new("RGB", (200, 100), (200, 20, 20)).save(buffer, format="JPEG", exif=exif)

    response = _put_avatar(client, buffer.getvalue())
    assert response.status_code == 200, response.text
    served = client.get(response.json()["avatarUrl"])
    with Image.open(io.BytesIO(served.content)) as image:
        assert image.size == (100, 200)
        assert "exif" not in image.info


def test_delete_clears_reference_and_reclaims_unreferenced_bytes(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    response = _put_avatar(client, _image_bytes("PNG"))
    assert response.status_code == 200, response.text

    with app.state.session_factory() as session:
        from app.domain.models import User

        user_id = client.get("/api/v1/me/profile").json()["userId"]
        profile = session.get(UserProfile, user_id)
        assert profile is not None
        sha = profile.avatar_sha
        assert sha is not None
        assert session.get(Blob, sha) is not None
        assert app.state.blobs.has(sha)

    removed = client.delete("/api/v1/me/profile/avatar")
    assert removed.status_code == 200, removed.text
    assert removed.json()["avatarUrl"] is None
    assert client.get("/api/v1/me/profile/avatar").status_code == 404

    with app.state.session_factory() as session:
        from app.domain.models import User

        assert session.get(Blob, sha) is None
        user_row = session.get(User, user_id)
        assert user_row is not None
    assert not app.state.blobs.has(sha)


def test_shared_avatar_bytes_survive_one_owners_delete(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    response = _put_avatar(client, _image_bytes("PNG"))
    assert response.status_code == 200, response.text

    with app.state.session_factory() as session:
        from app.domain.models import User
        from app.services.platform.user_avatars import store_user_avatar
        from app.services.platform.user_profiles import ensure_user_profile

        user_id = client.get("/api/v1/me/profile").json()["userId"]
        profile = session.get(UserProfile, user_id)
        assert profile is not None
        sha = profile.avatar_sha
        assert sha is not None
        shared = app.state.blobs.get(sha)
        assert shared is not None
        mime = session.get(Blob, sha).mime

        other = StudyUserStore(app.state.session_factory).create(
            email="other-avatar@study.local", password_hash=None
        )
        other_row = session.get(User, other.id)
        assert other_row is not None
        ensure_user_profile(session, other_row)
        store_user_avatar(session, app.state.blobs, other_row, shared, mime)
        assert session.get(UserProfile, other.id).avatar_sha == sha

    removed = client.delete("/api/v1/me/profile/avatar")
    assert removed.status_code == 200, removed.text
    with app.state.session_factory() as session:
        assert session.get(Blob, sha) is not None
        assert session.scalars(select(Blob).where(Blob.sha256 == sha)).one()
    assert app.state.blobs.has(sha)


def test_avatar_csrf_is_required(client: TestClient) -> None:
    token = _saved_header(client, "X-CSRF-Token")
    client.headers.pop("X-CSRF-Token", None)
    try:
        response = _put_avatar(client, _image_bytes("PNG"))
        assert response.status_code == 403, response.text
        assert client.delete("/api/v1/me/profile/avatar").status_code == 403
    finally:
        _restore_header(client, "X-CSRF-Token", token)


def test_avatar_delete_csrf_is_required_and_keeps_avatar(client: TestClient) -> None:
    uploaded = _put_avatar(client, _image_bytes("PNG"))
    assert uploaded.status_code == 200, uploaded.text
    token = _saved_header(client, "X-CSRF-Token")
    client.headers.pop("X-CSRF-Token", None)
    try:
        response = client.delete("/api/v1/me/profile/avatar")
    finally:
        _restore_header(client, "X-CSRF-Token", token)
    assert response.status_code == 403, response.text
    assert _profile(client)["avatarUrl"] is not None
    assert client.get(_profile(client)["avatarUrl"]).status_code == 200


def test_avatar_serves_sniffed_mime_not_shared_blob_mime(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    raw = _image_bytes("PNG")
    normalized, actual_mime = normalize_avatar(raw)
    assert actual_mime == "image/png"
    sha = hashlib.sha256(normalized).hexdigest()
    with app.state.session_factory() as session:
        stored = app.state.blobs.put(normalized, mime="image/jpeg", session=session)
        session.commit()
        assert stored.sha256 == sha
        row = session.get(Blob, sha)
        assert row is not None
        assert row.mime == "image/jpeg"

    # Uploading the same image resolves to the shared blob row whose stored
    # MIME was pre-seeded differently; GET still serves the sniffed bytes type.
    response = _put_avatar(client, raw)
    assert response.status_code == 200, response.text
    assert response.json()["avatarUrl"] == f"/api/v1/me/profile/avatar?v={sha[:8]}"
    served = client.get(response.json()["avatarUrl"])
    assert served.status_code == 200, served.text
    assert served.headers["content-type"] == "image/png"
    assert served.headers["content-disposition"] == "inline"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"] == "private, max-age=300"
    assert "cookie" in served.headers["vary"].lower()
    assert served.headers["etag"]


def _plain_user(app: FastAPI, email: str) -> TestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    return AnonymousTestClient(
        app, headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile}
    )


def _delete_account(client: TestClient) -> Response:
    return client.request(
        "DELETE",
        "/api/v1/me",
        json={"password": "fixture-password-study"},
    )


def test_account_deletion_reclaims_avatar_blob(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = _plain_user(app, "avatar-erase-account@study.local")
    uploaded = _put_avatar(owner, _image_bytes("PNG"))
    assert uploaded.status_code == 200, uploaded.text
    user_id = owner.get("/api/v1/me/profile").json()["userId"]
    with app.state.session_factory() as session:
        profile = session.get(UserProfile, user_id)
        assert profile is not None
        sha = profile.avatar_sha
        assert sha is not None
        assert session.get(Blob, sha) is not None
    assert app.state.blobs.has(sha)

    deleted = _delete_account(owner)
    assert deleted.status_code == 204, deleted.text
    with app.state.session_factory() as session:
        assert session.get(UserProfile, user_id) is None
        assert session.get(Blob, sha) is None
    assert not app.state.blobs.has(sha)


def test_account_deletion_keeps_shared_avatar_bytes_for_other_user(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    first = _plain_user(app, "avatar-shared-first@study.local")
    second = _plain_user(app, "avatar-shared-second@study.local")
    image = _image_bytes("PNG")
    assert _put_avatar(first, image).status_code == 200
    assert _put_avatar(second, image).status_code == 200
    first_id = first.get("/api/v1/me/profile").json()["userId"]
    second_id = second.get("/api/v1/me/profile").json()["userId"]
    with app.state.session_factory() as session:
        first_profile = session.get(UserProfile, first_id)
        second_profile = session.get(UserProfile, second_id)
        assert first_profile is not None and second_profile is not None
        sha = first_profile.avatar_sha
        assert sha is not None
        assert second_profile.avatar_sha == sha

    deleted_first = _delete_account(first)
    assert deleted_first.status_code == 204, deleted_first.text
    with app.state.session_factory() as session:
        assert session.get(UserProfile, first_id) is None
        second_profile = session.get(UserProfile, second_id)
        assert second_profile is not None and second_profile.avatar_sha == sha
        assert session.get(Blob, sha) is not None
    assert app.state.blobs.has(sha)

    deleted_second = _delete_account(second)
    assert deleted_second.status_code == 204, deleted_second.text
    with app.state.session_factory() as session:
        assert session.get(Blob, sha) is None
    assert not app.state.blobs.has(sha)


def test_account_deletion_keeps_avatar_bytes_referenced_by_material(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = _plain_user(app, "avatar-material-owner@study.local")
    keeper = _plain_user(app, "avatar-material-keeper@study.local")
    uploaded = _put_avatar(owner, _image_bytes("PNG"))
    assert uploaded.status_code == 200, uploaded.text
    owner_id = owner.get("/api/v1/me/profile").json()["userId"]
    keeper_profile_id = str(keeper.headers["X-Profile-Id"])
    with app.state.session_factory() as session:
        owner_profile = session.get(UserProfile, owner_id)
        assert owner_profile is not None and owner_profile.avatar_sha is not None
        sha = owner_profile.avatar_sha
        course = Course(profile_id=keeper_profile_id, title="Shared avatar material")
        session.add(course)
        session.flush()
        session.add(
            Material(
                profile_id=keeper_profile_id,
                course_id=course.id,
                kind="image",
                title="Shared avatar image",
                filename="avatar.png",
                mime="image/png",
                status="ready",
                blob_sha=sha,
            )
        )
        session.commit()

    deleted = _delete_account(owner)
    assert deleted.status_code == 204, deleted.text
    with app.state.session_factory() as session:
        assert session.get(UserProfile, owner_id) is None
        assert session.get(Blob, sha) is not None
        shared = session.scalars(select(Material).where(Material.blob_sha == sha)).all()
        assert len(shared) == 1
    assert app.state.blobs.has(sha)


def test_account_deletion_reclaim_failure_keeps_blob_discoverable_for_sweep(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner = _plain_user(app, "avatar-reclaim-failure@study.local")
    uploaded = _put_avatar(owner, _image_bytes("PNG"))
    assert uploaded.status_code == 200, uploaded.text
    user_id = owner.get("/api/v1/me/profile").json()["userId"]
    with app.state.session_factory() as session:
        profile = session.get(UserProfile, user_id)
        assert profile is not None and profile.avatar_sha is not None
        sha = profile.avatar_sha
    real_delete = app.state.blobs.delete

    def failing_delete(sha256: str) -> bool:
        raise StorageError("backend unavailable")

    monkeypatch.setattr(app.state.blobs, "delete", failing_delete)
    deleted = _delete_account(owner)
    assert deleted.status_code == 204, deleted.text
    with app.state.session_factory() as session:
        assert session.get(User, user_id) is None
        assert session.get(UserProfile, user_id) is None
        assert session.get(Blob, sha) is not None
    assert app.state.blobs.has(sha)

    monkeypatch.setattr(app.state.blobs, "delete", real_delete)
    with app.state.session_factory() as session:
        orphans = find_orphan_blobs(session, app.state.blobs, dry_run=False)
        assert sha in {orphan.sha256 for orphan in orphans}
        assert session.get(Blob, sha) is None
    assert not app.state.blobs.has(sha)


def _user_with_avatar_blob(app: FastAPI, email: str) -> tuple[str, str]:
    factory = app.state.session_factory
    users = StudyUserStore(factory)
    owner = users.create(email=email, password_hash=None)
    with factory() as session:
        stored = app.state.blobs.put(_image_bytes("PNG"), mime="image/png", session=session)
        profile = session.get(UserProfile, owner.id)
        assert profile is not None
        profile.avatar_sha = stored.sha256
        session.commit()
    return owner.id, stored.sha256


def test_study_user_store_delete_collects_avatar_and_calls_media_hook_once(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    user_id, sha = _user_with_avatar_blob(app, "avatar-store-delete@study.local")
    with app.state.session_factory() as session:
        session.add(Profile(user_id=user_id, name="Second workspace", is_default=False))
        session.commit()
    calls: list[tuple[set[str], set[str], str]] = []

    def hook(asset_ids: set[str], blob_shas: set[str], owner_user_id: str) -> None:
        calls.append((set(asset_ids), set(blob_shas), owner_user_id))

    StudyUserStore(app.state.session_factory, on_media_erased=hook).delete(user_id)
    assert calls == [(set(), {sha}, user_id)]
    with app.state.session_factory() as session:
        assert session.get(User, user_id) is None
        assert session.get(UserProfile, user_id) is None
        assert session.scalars(select(Profile).where(Profile.user_id == user_id)).all() == []
        assert session.get(Blob, sha) is not None


def test_study_user_store_delete_without_avatar_skips_media_hook(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    factory = app.state.session_factory
    owner = StudyUserStore(factory).create(
        email="avatar-store-absent@study.local", password_hash=None
    )
    calls: list[tuple[set[str], set[str], str]] = []

    def hook(asset_ids: set[str], blob_shas: set[str], owner_user_id: str) -> None:
        calls.append((set(asset_ids), set(blob_shas), owner_user_id))

    StudyUserStore(factory, on_media_erased=hook).delete(owner.id)
    assert calls == []
    with factory() as session:
        assert session.get(User, owner.id) is None
        assert session.get(UserProfile, owner.id) is None


def test_study_user_store_delete_hook_failure_keeps_deletion_committed(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    user_id, sha = _user_with_avatar_blob(app, "avatar-store-hook-fail@study.local")
    calls: list[set[str]] = []

    def failing_hook(asset_ids: set[str], blob_shas: set[str], owner_user_id: str) -> None:
        calls.append(set(blob_shas))
        raise RuntimeError("reclaim exploded")

    StudyUserStore(app.state.session_factory, on_media_erased=failing_hook).delete(user_id)
    assert calls == [{sha}]
    with app.state.session_factory() as session:
        assert session.get(User, user_id) is None
        assert session.get(UserProfile, user_id) is None
        assert session.get(Blob, sha) is not None


def test_avatar_get_is_404_when_unset_and_401_when_anonymous(
    client: TestClient, raw_client: TestClient
) -> None:
    assert client.get("/api/v1/me/profile/avatar").status_code == 404
    assert raw_client.get("/api/v1/me/profile/avatar").status_code == 401


def test_avatar_etag_returns_304(client: TestClient) -> None:
    response = _put_avatar(client, _image_bytes("PNG"))
    assert response.status_code == 200, response.text
    served = client.get(response.json()["avatarUrl"])
    etag = served.headers["etag"]
    cached = client.get(response.json()["avatarUrl"], headers={"If-None-Match": etag})
    assert cached.status_code == 304


def test_avatar_upload_is_rate_limited(client: TestClient) -> None:
    image = _image_bytes("PNG", size=(8, 8))
    statuses = [_put_avatar(client, image).status_code for _ in range(11)]
    assert statuses[:10] == [200] * 10, statuses
    assert statuses[10] == 429, statuses
