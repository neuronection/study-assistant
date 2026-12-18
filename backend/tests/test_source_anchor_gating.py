import hashlib
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import Settings
from app.domain.models import Course, DocumentAnchor, Material, Profile, User
from app.main import create_app
from app.services.source.revisions import record_material_revision


@contextmanager
def _anchor_client(**flags: Any) -> Iterator[TestClient]:
    tmp = Path(tempfile.mkdtemp(prefix="sa-source-anchor-"))
    settings = Settings(data_dir=tmp, log_level="WARNING", **flags)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _course(client: TestClient) -> str:
    response = client.post("/api/v1/courses", json={"title": "Anchor gating"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _owned_material(
    app: FastAPI,
    profile_id: str,
    course_id: str,
    *,
    kind: str = "code",
    filename: str = "owned.py",
    data: bytes = b"print(1)\n",
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(data, session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind=kind,
            title="Owned",
            filename=filename,
            blob_sha=blob.sha256,
            status="ready",
        )
        session.add(material)
        session.flush()
        revision = record_material_revision(session, material=material, blob_sha=blob.sha256)
        assert revision is not None
        session.commit()
        return str(material.id), str(revision.id)


def _foreign_material(app: FastAPI) -> str:
    with app.state.session_factory() as session:
        user = User(email=f"anchor-foreign-{uuid.uuid4().hex[:8]}@test.local", password_hash=None)
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, name="Foreign", is_default=True)
        session.add(profile)
        session.flush()
        course = Course(profile_id=profile.id, title="Foreign")
        session.add(course)
        session.flush()
        material = Material(
            profile_id=profile.id,
            course_id=course.id,
            kind="code",
            title="Foreign",
            filename="foreign.py",
            status="ready",
        )
        session.add(material)
        session.commit()
        return str(material.id)


def _source_anchor_body(
    revision_id: str,
    *,
    anchor_kind: str = "code_range",
    unit_key: str = "code",
    start_byte: int = 0,
    end_byte: int = 5,
) -> dict[str, Any]:
    return {
        "anchor_kind": anchor_kind,
        "revision_id": revision_id,
        "unit_key": unit_key,
        "start_byte": start_byte,
        "end_byte": end_byte,
    }


def _source_payload(revision_id: str) -> dict[str, Any]:
    return {
        "coordinate_space": "source",
        "format_id": "code",
        "revision_id": revision_id,
        "revision_key": "a" * 64,
        "unit_key": "code",
        "source_digest": hashlib.sha256(b"print").hexdigest(),
        "start_byte": 0,
        "end_byte": 5,
        "start_utf16": 0,
        "end_utf16": 5,
        "line_start": 1,
        "line_end": 2,
        "column_start": 0,
        "column_end": 5,
        "unit_kind": "code",
    }


def test_source_anchor_disabled_flag_503_after_hidden_ownership_checks() -> None:
    with _anchor_client() as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id, revision_id = _owned_material(app, profile_id, course_id)
        foreign_id = _foreign_material(app)

        disabled = client.post(
            f"/api/v1/materials/{material_id}/anchors",
            json=_source_anchor_body(revision_id),
        )
        assert disabled.status_code == 503, disabled.text
        assert disabled.json()["detail"]["code"] == "feature_disabled"
        assert disabled.headers.get("cache-control") == "no-store"
        assert "quote_mac" not in disabled.text

        malformed = client.post(
            "/api/v1/materials/not-a-uuid/anchors",
            json=_source_anchor_body(str(uuid.uuid4())),
        )
        assert malformed.status_code == 404
        assert malformed.json()["detail"]["code"] == "material_not_found"
        assert "not-a-uuid" not in malformed.text
        foreign = client.post(
            f"/api/v1/materials/{foreign_id}/anchors",
            json=_source_anchor_body(str(uuid.uuid4())),
        )
        assert foreign.status_code == 404
        assert foreign.json()["detail"]["code"] == "material_not_found"
        assert foreign_id not in foreign.text
        with app.state.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(DocumentAnchor)) == 0


def test_source_anchor_enabled_creation_rejects_client_quote_and_patch_immutability() -> None:
    with _anchor_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id, revision_id = _owned_material(app, profile_id, course_id)

        for kind in ("code_range", "cell_range"):
            rejected = client.post(
                f"/api/v1/materials/{material_id}/anchors",
                json={
                    **_source_anchor_body(revision_id, anchor_kind=kind),
                    "quote": "forged client quote",
                    "payload": _source_payload(revision_id),
                },
            )
            assert rejected.status_code == 422, rejected.text
            assert "quote_mac" not in rejected.text

        legacy = client.post(
            f"/api/v1/materials/{material_id}/anchors",
            json={"anchor_kind": "card_ref", "payload": {"exercise_id": "exercise-1"}},
        )
        assert legacy.status_code == 201, legacy.text
        legacy_body = legacy.json()
        assert legacy_body["anchor_kind"] == "card_ref"
        assert "quote_mac" not in legacy_body
        assert "mac_key_version" not in legacy_body
        legacy_id = legacy_body["id"]

        legacy_patch = client.patch(
            f"/api/v1/anchors/{legacy_id}",
            json={"payload": {"exercise_id": "exercise-2"}},
        )
        assert legacy_patch.status_code == 200, legacy_patch.text
        assert legacy_patch.json()["payload"] == {"exercise_id": "exercise-2"}

        created = client.post(
            f"/api/v1/materials/{material_id}/anchors",
            json=_source_anchor_body(revision_id),
        )
        assert created.status_code == 201, created.text
        source_anchor_id = created.json()["id"]
        assert "quote_mac" not in created.text
        assert "mac_key_version" not in created.text
        original_payload = dict(created.json()["payload"])

        rewrite = client.patch(
            f"/api/v1/anchors/{source_anchor_id}",
            json={"payload": {**original_payload, "start_byte": 1}},
        )
        assert rewrite.status_code == 422, rewrite.text
        assert rewrite.json()["detail"]["code"] == "anchor_payload_immutable"
        assert rewrite.headers.get("cache-control") == "no-store"

        metadata_patch = client.patch(
            f"/api/v1/anchors/{source_anchor_id}",
            json={"color": "green", "note_md": "metadata only"},
        )
        assert metadata_patch.status_code == 200, metadata_patch.text
        assert metadata_patch.json()["color"] == "green"
        assert metadata_patch.json()["payload"] == original_payload
        assert "quote_mac" not in metadata_patch.json()
        assert "mac_key_version" not in metadata_patch.json()
        with app.state.session_factory() as session:
            stored = session.get(DocumentAnchor, source_anchor_id)
            assert stored is not None
            assert stored.payload == original_payload
            assert stored.quote_mac is not None
            assert stored.mac_key_version == "v1"
