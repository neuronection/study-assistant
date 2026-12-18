from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import config as app_config
from app.core.config import Settings
from app.domain.models import (
    Course,
    DocumentAnchor,
    Material,
    Profile,
    SourceRevision,
    SourceUnit,
    User,
)
from app.main import create_app
from app.services.content import annotations as annotations_service
from app.services.platform import evidence as evidence_service
from app.services.platform.evidence import EvidenceUnavailable, verify_quote_text
from app.services.source.locate import compute_line_starts
from app.services.source.revisions import record_material_revision

BODY = "alpha = 1\r\nbeta = '\U0001f600'\r\ngamma = 3\n"


@contextmanager
def _client(tmp_path: Path, *, flags: dict[str, Any]) -> Iterator[TestClient]:
    settings = Settings(data_dir=tmp_path, log_level="WARNING", app_env="test", **flags)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _profile_id(client: TestClient) -> str:
    return str(client.get("/api/v1/profiles").json()[0]["id"])


def _course(client: TestClient) -> str:
    response = client.post("/api/v1/courses", json={"title": "Source anchors"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _seed_code(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    data: bytes = BODY.encode(),
    filename: str = "sample.py",
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(data, session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="code",
            title=Path(filename).stem,
            filename=filename,
            blob_sha=blob.sha256,
            status="ready",
        )
        session.add(material)
        session.flush()
        revision = record_material_revision(session, material=material, blob_sha=blob.sha256)
        assert revision is not None
        session.commit()
        return material.id, revision.id


def _seed_notebook(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    text: str = "print(1)\nprint(2)\n",
    unit_key: str = "cell-0000",
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(b"{}", session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="notebook",
            title="Notebook",
            filename="lesson.ipynb",
            blob_sha=blob.sha256,
            status="ready",
        )
        session.add(material)
        session.flush()
        revision = SourceRevision(
            profile_id=profile_id,
            material_id=material.id,
            revision_key=blob.sha256,
            original_blob_sha=blob.sha256,
            format_id="notebook",
            projector_version="1",
            projection_status="ready",
            truncated=False,
        )
        session.add(revision)
        session.flush()
        encoded = text.encode("utf-8")
        starts = compute_line_starts(text)
        session.add(
            SourceUnit(
                revision_id=revision.id,
                unit_key=unit_key,
                profile_id=profile_id,
                ordinal=0,
                kind="notebook_code",
                text=text,
                byte_length=len(encoded),
                source_digest=hashlib.sha256(encoded).hexdigest(),
                line_starts=starts,
                line_count=len(starts),
            )
        )
        session.commit()
        return material.id, revision.id


def _seed_ready_code_unit(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    text: str,
    filename: str = "unsafe.py",
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(b"placeholder", session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="code",
            title="Unsafe",
            filename=filename,
            blob_sha=blob.sha256,
            status="ready",
        )
        session.add(material)
        session.flush()
        revision = SourceRevision(
            profile_id=profile_id,
            material_id=material.id,
            revision_key=blob.sha256,
            original_blob_sha=blob.sha256,
            format_id="code",
            projector_version="1",
            projection_status="ready",
            truncated=False,
        )
        session.add(revision)
        session.flush()
        encoded = text.encode("utf-8")
        starts = compute_line_starts(text)
        session.add(
            SourceUnit(
                revision_id=revision.id,
                unit_key="code",
                profile_id=profile_id,
                ordinal=0,
                kind="code",
                text=text,
                byte_length=len(encoded),
                source_digest=hashlib.sha256(encoded).hexdigest(),
                line_starts=starts,
                line_count=len(starts),
            )
        )
        session.commit()
        return material.id, revision.id


def _post_anchor(client: TestClient, material_id: str, body: dict[str, Any]) -> Any:
    return client.post(f"/api/v1/materials/{material_id}/anchors", json=body)


def _source_anchor_body(
    revision_id: str,
    *,
    anchor_kind: str = "code_range",
    unit_key: str = "code",
    start_byte: int = 0,
    end_byte: int = 5,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "anchor_kind": anchor_kind,
        "revision_id": revision_id,
        "unit_key": unit_key,
        "start_byte": start_byte,
        "end_byte": end_byte,
        "color": "green",
        "note_md": "important",
        **extra,
    }


def test_code_anchor_creation_server_resolved_keyed_mac_no_label_and_response_hides_mac(
    tmp_path: Path,
) -> None:
    with _client(
        tmp_path, flags={"source_code_enabled": True, "source_notebook_enabled": True}
    ) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_code(app, profile_id=profile_id, course_id=course_id)
        created = _post_anchor(
            client,
            material_id,
            _source_anchor_body(revision_id, start_byte=0, end_byte=9),
        )
        assert created.status_code == 201, created.text
        assert created.headers.get("cache-control") == "no-store"
        body = created.json()
        assert body["anchor_kind"] == "code_range"
        assert body["material_id"] == material_id
        assert body["quote"] == "alpha = 1"
        assert body["page"] is None
        assert "safe_label" not in body
        assert "quote_mac" not in created.text
        assert "mac_key_version" not in created.text
        payload = body["payload"]
        assert payload["coordinate_space"] == "source"
        assert payload["format_id"] == "code"
        assert payload["revision_id"] == revision_id
        assert payload["revision_key"] == hashlib.sha256(BODY.encode()).hexdigest()
        assert payload["unit_key"] == "code"
        assert payload["unit_kind"] == "code"
        assert payload["source_digest"] == hashlib.sha256(BODY.encode()).hexdigest()
        assert payload["start_byte"] == 0 and payload["end_byte"] == 9
        assert payload["line_start"] == 1 and payload["line_end"] == 2
        assert payload["column_start"] == 0 and payload["column_end"] == 9
        assert "safe_label" not in payload
        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, body["id"])
            assert row is not None
            assert row.quote == "alpha = 1"
            assert row.quote_mac is not None
            assert row.mac_key_version == "v1"
            assert verify_quote_text(row.quote or "", row.quote_mac, row.mac_key_version or "")
            assert row.quote_mac != hashlib.sha256(b"alpha = 1").hexdigest()
            assert row.payload == payload
            revision = db.get(SourceRevision, revision_id)
            assert revision is not None and revision.projection_status == "ready"

        listed = client.get(f"/api/v1/materials/{material_id}/anchors")
        assert listed.status_code == 200, listed.text
        assert "quote_mac" not in listed.text
        assert "mac_key_version" not in listed.text
        fetched = client.get(f"/api/v1/anchors/{body['id']}")
        assert fetched.status_code == 200, fetched.text
        assert "quote_mac" not in fetched.text
        assert "mac_key_version" not in fetched.text
        patched = client.patch(
            f"/api/v1/anchors/{body['id']}",
            json={"color": "blue", "note_md": "updated"},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["payload"] == payload
        assert patched.json()["quote"] == "alpha = 1"
        assert "quote_mac" not in patched.text
        assert "mac_key_version" not in patched.text
        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, body["id"])
            assert row is not None
            assert row.color == "blue"
            assert row.note_md == "updated"
            assert row.quote_mac is not None


def test_cell_range_anchor_creation_notebook(tmp_path: Path) -> None:
    with _client(
        tmp_path, flags={"source_code_enabled": True, "source_notebook_enabled": True}
    ) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_notebook(app, profile_id=profile_id, course_id=course_id)
        cell_text = "print(1)\nprint(2)\n"
        created = _post_anchor(
            client,
            material_id,
            _source_anchor_body(
                revision_id,
                anchor_kind="cell_range",
                unit_key="cell-0000",
                start_byte=0,
                end_byte=8,
            ),
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["anchor_kind"] == "cell_range"
        assert body["quote"] == "print(1)"
        assert body["payload"]["format_id"] == "notebook"
        assert body["payload"]["unit_key"] == "cell-0000"
        assert body["payload"]["unit_kind"] == "notebook_code"
        assert body["payload"]["source_digest"] == hashlib.sha256(cell_text.encode()).hexdigest()
        assert "quote_mac" not in created.text
        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, body["id"])
            assert row is not None
            assert row.quote_mac is not None
            assert verify_quote_text(row.quote or "", row.quote_mac, row.mac_key_version or "")
        wrong_kind = _post_anchor(
            client,
            material_id,
            _source_anchor_body(revision_id, anchor_kind="code_range", unit_key="cell-0000"),
        )
        assert wrong_kind.status_code == 422, wrong_kind.text
        unknown_unit = _post_anchor(
            client,
            material_id,
            _source_anchor_body(revision_id, anchor_kind="cell_range", unit_key="cell-9999"),
        )
        assert unknown_unit.status_code == 404
        assert unknown_unit.json()["detail"]["code"] == "source_not_found"

        code_material, code_revision = _seed_code(app, profile_id=profile_id, course_id=course_id)
        wrong_format = _post_anchor(
            client,
            code_material,
            _source_anchor_body(code_revision, anchor_kind="cell_range", unit_key="cell-0000"),
        )
        assert wrong_format.status_code == 422, wrong_format.text


def test_anchor_patch_payload_and_revision_rewrite_rejected(tmp_path: Path) -> None:
    with _client(tmp_path, flags={"source_code_enabled": True}) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_code(app, profile_id=profile_id, course_id=course_id)
        created = _post_anchor(client, material_id, _source_anchor_body(revision_id))
        assert created.status_code == 201, created.text
        anchor_id = created.json()["id"]
        original_payload = created.json()["payload"]
        rewrite = client.patch(
            f"/api/v1/anchors/{anchor_id}",
            json={"payload": {**original_payload, "start_byte": 1}},
        )
        assert rewrite.status_code == 422, rewrite.text
        assert rewrite.json()["detail"]["code"] == "anchor_payload_immutable"
        assert rewrite.headers.get("cache-control") == "no-store"
        for extra in (
            {"quote": "forged quote"},
            {"revision_id": revision_id},
            {"anchor_kind": "text_range"},
            {"source_digest": "0" * 64},
            {"quote_mac": "0" * 64},
            {"mac_key_version": "v1"},
        ):
            rejected = client.patch(f"/api/v1/anchors/{anchor_id}", json=extra)
            assert rejected.status_code == 422, (extra, rejected.text)
        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, anchor_id)
            assert row is not None
            assert row.payload == original_payload


def test_source_anchor_validation_negatives_stale_range_unit_unsafe_and_hidden_404(
    tmp_path: Path,
) -> None:
    with _client(tmp_path, flags={"source_code_enabled": True}) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_code(app, profile_id=profile_id, course_id=course_id)
        data = BODY.encode()
        emoji_start = data.index("\U0001f600".encode())
        crlf_start = data.index(b"\r\n")
        for start, end in (
            (0, len(data) + 1),
            (0, 0),
            (4, 3),
            (emoji_start + 1, emoji_start + 4),
            (crlf_start + 1, crlf_start + 4),
        ):
            bad = _post_anchor(
                client,
                material_id,
                _source_anchor_body(revision_id, start_byte=start, end_byte=end),
            )
            assert bad.status_code == 422, ((start, end), bad.text)
            assert bad.json()["detail"]["code"] == "invalid_source_range"
            assert bad.headers.get("pragma") == "no-cache"

        wrong_unit = _post_anchor(
            client,
            material_id,
            _source_anchor_body(revision_id, unit_key="wrong-unit"),
        )
        assert wrong_unit.status_code == 422, wrong_unit.text
        assert wrong_unit.json()["detail"]["code"] == "invalid_source_range"

        unsafe_material, unsafe_revision = _seed_ready_code_unit(
            app,
            profile_id=profile_id,
            course_id=course_id,
            text="a\u202eb",
        )
        unsafe = _post_anchor(
            client,
            unsafe_material,
            _source_anchor_body(unsafe_revision, start_byte=0, end_byte=4),
        )
        assert unsafe.status_code == 422, unsafe.text
        assert unsafe.json()["detail"]["code"] == "validation_error"
        assert "\u202e" not in unsafe.text

        malformed = _post_anchor(client, "not-a-uuid", _source_anchor_body(revision_id))
        assert malformed.status_code == 404
        assert malformed.json()["detail"]["code"] == "material_not_found"
        assert "not-a-uuid" not in malformed.text
        assert malformed.headers.get("pragma") == "no-cache"

        with app.state.session_factory() as db:
            user = User(email="anchor-foreign@test.local", password_hash=None)
            db.add(user)
            db.flush()
            profile = Profile(user_id=user.id, name="Foreign", is_default=True)
            db.add(profile)
            db.flush()
            course = Course(profile_id=profile.id, title="Foreign")
            db.add(course)
            db.flush()
            blob = app.state.blobs.put(b"foreign = 1\n", session=db)
            foreign = Material(
                profile_id=profile.id,
                course_id=course.id,
                kind="code",
                title="Foreign",
                filename="foreign.py",
                blob_sha=blob.sha256,
                status="ready",
            )
            db.add(foreign)
            db.flush()
            foreign_rev = record_material_revision(db, material=foreign, blob_sha=blob.sha256)
            assert foreign_rev is not None
            db.commit()
            foreign_material_id = foreign.id
            foreign_revision_id = foreign_rev.id
        foreign_response = _post_anchor(
            client,
            foreign_material_id,
            _source_anchor_body(foreign_revision_id),
        )
        assert foreign_response.status_code == 404
        assert foreign_response.json()["detail"]["code"] == "material_not_found"
        assert foreign_material_id not in foreign_response.text
        foreign_revision = _post_anchor(
            client,
            material_id,
            _source_anchor_body(foreign_revision_id),
        )
        assert foreign_revision.status_code == 404
        assert foreign_revision.json()["detail"]["code"] == "source_not_found"

        for extra in (
            {"quote": "forged quote"},
            {"payload": {"coordinate_space": "source"}},
            {"source_digest": "0" * 64},
            {"quote_mac": "0" * 64},
            {"mac_key_version": "v1"},
        ):
            rejected = _post_anchor(
                client,
                material_id,
                _source_anchor_body(revision_id, **extra),
            )
            assert rejected.status_code == 422, (extra, rejected.text)
        legacy_shape = _post_anchor(
            client,
            material_id,
            {
                "anchor_kind": "code_range",
                "quote": "forged quote",
                "payload": {"start_byte": 0},
            },
        )
        assert legacy_shape.status_code == 422, legacy_shape.text

        with app.state.session_factory() as db:
            material = db.get(Material, material_id)
            assert material is not None
            replacement = app.state.blobs.put(b"changed = 1\n", session=db)
            material.blob_sha = replacement.sha256
            db.commit()
        stale = _post_anchor(client, material_id, _source_anchor_body(revision_id))
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "source_revision_stale"


def _rotate_mac(monkeypatch: pytest.MonkeyPatch, *, active: str, previous: str) -> None:
    settings = app_config.get_settings()
    rotated = Settings.model_validate(
        {
            **settings.model_dump(),
            "evidence_mac_active_version": active,
            "evidence_mac_previous_versions": previous,
        }
    )
    monkeypatch.setattr("app.core.config.get_settings", lambda: rotated)
    evidence_service.reset_request_mac_key_cache()


def _assert_integrity_failure(response: Any) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "anchor_integrity_invalid"
    assert response.headers.get("cache-control") == "no-store"
    assert response.headers.get("pragma") == "no-cache"


def test_source_anchor_mac_rotation_active_previous_unknown_unreadable_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, flags={"source_code_enabled": True}) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_code(app, profile_id=profile_id, course_id=course_id)
        first = _post_anchor(client, material_id, _source_anchor_body(revision_id))
        assert first.status_code == 201, first.text
        first_id = first.json()["id"]
        assert client.get(f"/api/v1/anchors/{first_id}").status_code == 200
        with app.state.session_factory() as db:
            first_row = db.get(DocumentAnchor, first_id)
            assert first_row is not None
            first_quote = first_row.quote or ""
            first_mac = first_row.quote_mac or ""
            assert first_row.mac_key_version == "v1"
        _rotate_mac(monkeypatch, active="v2", previous="v1")
        rotated_get = client.get(f"/api/v1/anchors/{first_id}")
        assert rotated_get.status_code == 200, rotated_get.text
        assert rotated_get.json()["quote"] == "alpha"
        second = _post_anchor(
            client, material_id, _source_anchor_body(revision_id, start_byte=0, end_byte=9)
        )
        assert second.status_code == 201, second.text
        second_id = second.json()["id"]
        assert client.get(f"/api/v1/anchors/{second_id}").status_code == 200
        listed = client.get(f"/api/v1/materials/{material_id}/anchors")
        assert listed.status_code == 200, listed.text
        assert {row["id"] for row in listed.json()} == {first_id, second_id}
        with app.state.session_factory() as db:
            second_row = db.get(DocumentAnchor, second_id)
            assert second_row is not None
            second_quote = second_row.quote or ""
            second_mac = second_row.quote_mac or ""
            assert second_row.mac_key_version == "v2"
        assert verify_quote_text(first_quote, first_mac, "v1") is True
        assert verify_quote_text(second_quote, second_mac, "v2") is True
        assert verify_quote_text(first_quote + " tampered", first_mac, "v1") is False
        assert verify_quote_text(first_quote, first_mac, "v9") is False

        with app.state.session_factory() as db:
            first_row = db.get(DocumentAnchor, first_id)
            assert first_row is not None
            first_row.mac_key_version = "v9"
            db.commit()
        unknown_get = client.get(f"/api/v1/anchors/{first_id}")
        _assert_integrity_failure(unknown_get)
        assert "alpha = 1" not in unknown_get.text
        _assert_integrity_failure(client.get(f"/api/v1/materials/{material_id}/anchors"))
        _assert_integrity_failure(
            client.patch(
                f"/api/v1/anchors/{first_id}",
                json={"color": "red"},
            )
        )

        with app.state.session_factory() as db:
            first_row = db.get(DocumentAnchor, first_id)
            assert first_row is not None
            first_row.mac_key_version = "v1"
            db.commit()

        def unavailable(ref: str, *, label: str) -> bytes:
            raise EvidenceUnavailable(f"evidence {label} key is unavailable")

        evidence_service.reset_request_mac_key_cache()
        monkeypatch.setattr(evidence_service, "_load_readonly_mac_key", unavailable)
        unreadable_get = client.get(f"/api/v1/anchors/{first_id}")
        _assert_integrity_failure(unreadable_get)
        assert verify_quote_text(first_quote, first_mac, "v1") is False


def test_source_anchor_read_paths_fail_closed_on_tamper_and_missing_mac(
    tmp_path: Path,
) -> None:
    with _client(tmp_path, flags={"source_code_enabled": True}) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_code(app, profile_id=profile_id, course_id=course_id)
        created = _post_anchor(client, material_id, _source_anchor_body(revision_id))
        assert created.status_code == 201, created.text
        anchor_id = created.json()["id"]
        original_quote = created.json()["quote"]
        original_payload = dict(created.json()["payload"])
        with app.state.session_factory() as db:
            original = db.get(DocumentAnchor, anchor_id)
            assert original is not None
            original_mac = original.quote_mac or ""
        legacy = _post_anchor(
            client,
            material_id,
            {"anchor_kind": "card_ref", "payload": {"exercise_id": "exercise-1"}},
        )
        assert legacy.status_code == 201, legacy.text
        legacy_id = legacy.json()["id"]
        assert client.get(f"/api/v1/anchors/{legacy_id}").status_code == 200
        with app.state.session_factory() as db:
            legacy_row = db.get(DocumentAnchor, legacy_id)
            assert legacy_row is not None
            assert legacy_row.quote_mac is None
            assert legacy_row.mac_key_version is None

        # Tampered quote / MAC.
        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, anchor_id)
            assert row is not None
            row.quote = "forged quote"
            db.commit()
        for response in (
            client.get(f"/api/v1/anchors/{anchor_id}"),
            client.get(f"/api/v1/materials/{material_id}/anchors"),
            client.patch(f"/api/v1/anchors/{anchor_id}", json={"color": "blue"}),
        ):
            _assert_integrity_failure(response)
            assert "forged quote" not in response.text
        assert client.get(f"/api/v1/anchors/{legacy_id}").status_code == 200

        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, anchor_id)
            assert row is not None
            row.quote = original_quote
            row.quote_mac = "0" * 64
            db.commit()
        _assert_integrity_failure(client.get(f"/api/v1/anchors/{anchor_id}"))

        # Tampered payload offsets are not covered by the quote-only MAC; the
        # revision/unit/range binding revalidation must still reject them.
        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, anchor_id)
            assert row is not None
            row.quote_mac = original_mac
            row.payload = {**original_payload, "start_byte": 1, "column_start": 1}
            db.commit()
        _assert_integrity_failure(client.get(f"/api/v1/anchors/{anchor_id}"))

        with app.state.session_factory() as db:
            row = db.get(DocumentAnchor, anchor_id)
            assert row is not None
            row.payload = original_payload
            db.commit()
        assert client.get(f"/api/v1/anchors/{anchor_id}").status_code == 200

        # Missing source-anchor MAC/version fails closed; legacy rows keep nulls.
        for field in ("quote_mac", "mac_key_version"):
            with app.state.session_factory() as db:
                row = db.get(DocumentAnchor, anchor_id)
                assert row is not None
                setattr(row, field, None)
                db.commit()
            _assert_integrity_failure(client.get(f"/api/v1/anchors/{anchor_id}"))
            with app.state.session_factory() as db:
                row = db.get(DocumentAnchor, anchor_id)
                assert row is not None
                if field == "quote_mac":
                    row.quote_mac = original_mac
                else:
                    row.mac_key_version = "v1"
                db.commit()
        assert client.get(f"/api/v1/anchors/{anchor_id}").status_code == 200
        assert client.get(f"/api/v1/anchors/{legacy_id}").status_code == 200

        # Tampered unit text invalidates the revision/unit binding.
        with app.state.session_factory() as db:
            from app.domain.models import SourceUnit

            unit = db.scalar(select(SourceUnit).where(SourceUnit.revision_id == revision_id))
            assert unit is not None
            unit.text = "TAMPERED\n"
            db.commit()
        _assert_integrity_failure(client.get(f"/api/v1/anchors/{anchor_id}"))

        # Anchor ownership/material binding fails closed if the material target
        # disappears from the anchor's owned scope.
        with app.state.session_factory() as db:
            from app.domain.models import SourceUnit

            unit = db.scalar(select(SourceUnit).where(SourceUnit.revision_id == revision_id))
            assert unit is not None
            unit.text = BODY
            row = db.get(DocumentAnchor, anchor_id)
            assert row is not None
            row.material_id = None
            db.commit()
        _assert_integrity_failure(client.get(f"/api/v1/anchors/{anchor_id}"))


def test_client_quote_forbidden_never_find_quote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _client(tmp_path, flags={"source_code_enabled": True}) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_code(app, profile_id=profile_id, course_id=course_id)

        def forbidden(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("source anchors must never call find_quote")

        monkeypatch.setattr(annotations_service, "find_quote", forbidden)
        rejected = _post_anchor(
            client,
            material_id,
            _source_anchor_body(revision_id, quote="forged", payload={"start": 0}),
        )
        assert rejected.status_code == 422, rejected.text
        created = _post_anchor(client, material_id, _source_anchor_body(revision_id))
        assert created.status_code == 201, created.text
        with app.state.session_factory() as db:
            assert db.scalar(select(func.count()).select_from(DocumentAnchor)) == 1
