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


def _owned_material(app: FastAPI, profile_id: str, course_id: str) -> str:
    with app.state.session_factory() as session:
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="txt",
            title="Owned",
            filename="owned.txt",
            status="ready",
        )
        session.add(material)
        session.commit()
        return str(material.id)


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
            kind="txt",
            title="Foreign",
            filename="foreign.txt",
            status="ready",
        )
        session.add(material)
        session.commit()
        return str(material.id)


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


def test_source_anchor_creation_and_patch_payload_are_rejected() -> None:
    for flags in (
        {},
        {"source_code_enabled": True, "source_notebook_enabled": True},
    ):
        with _anchor_client(**flags) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            material_id = _owned_material(app, profile_id, course_id)
            foreign_id = _foreign_material(app)

            for kind in ("code_range", "cell_range"):
                rejected = client.post(
                    f"/api/v1/materials/{material_id}/anchors",
                    json={
                        "anchor_kind": kind,
                        "quote": "forged client quote",
                        "payload": _source_payload(str(uuid.uuid4())),
                    },
                )
                assert rejected.status_code == 503, rejected.text
                assert rejected.json()["detail"]["code"] == "feature_disabled"
                assert "quote_mac" not in rejected.json()["detail"]

            malformed = client.post(
                "/api/v1/materials/not-a-uuid/anchors",
                json={"anchor_kind": "code_range", "payload": _source_payload(str(uuid.uuid4()))},
            )
            assert malformed.status_code == 404
            assert "not-a-uuid" not in malformed.text
            foreign = client.post(
                f"/api/v1/materials/{foreign_id}/anchors",
                json={"anchor_kind": "code_range", "payload": _source_payload(str(uuid.uuid4()))},
            )
            assert foreign.status_code == 404
            assert foreign_id not in foreign.text
            with app.state.session_factory() as session:
                assert session.scalar(select(func.count()).select_from(DocumentAnchor)) == 0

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

            with app.state.session_factory() as session:
                source_anchor = DocumentAnchor(
                    profile_id=profile_id,
                    material_id=material_id,
                    anchor_kind="code_range",
                    payload=_source_payload(str(uuid.uuid4())),
                    source="user",
                )
                session.add(source_anchor)
                session.commit()
                source_anchor_id = source_anchor.id
                original_payload = dict(source_anchor.payload)

            rewrite = client.patch(
                f"/api/v1/anchors/{source_anchor_id}",
                json={"payload": {**_source_payload(str(uuid.uuid4())), "start_byte": 1}},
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
                assert stored.quote_mac is None
                assert stored.mac_key_version is None
