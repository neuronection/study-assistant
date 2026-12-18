from __future__ import annotations

import copy
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_chat_api import NoDescriber, NoEmbedder, ScriptedGateway

from app.core.config import Settings
from app.domain.models import (
    ChatMessage,
    ChatMessageEvidence,
    ChatSession,
    Course,
    Material,
    OperationLedger,
    Profile,
    SourceRevision,
    SourceUnit,
    StudyEvidence,
    User,
)
from app.main import create_app
from app.services.platform.evidence import verify_quote_text
from app.services.platform.evidence_approvals import ApprovalStale
from app.services.platform.evidence_turns import validate_turn_evidence
from app.services.source import service as source_service_module
from app.services.source.limits import SOURCE_UNIT_SLICE_MAX_BYTES
from app.services.source.revisions import record_material_revision
from app.services.source.service import reset_projection_gate

ACCOUNT = "alpha = 1\r\nbeta = '\U0001f600'\r\ngamma = 3\n"


@contextmanager
def _selection_client(
    tmp_path: Path,
    *,
    flags: dict[str, Any] | None = None,
    gateway: Any = None,
) -> Iterator[TestClient]:
    settings = Settings(
        data_dir=tmp_path,
        log_level="WARNING",
        app_env="test",
        **(flags if flags is not None else {"source_code_enabled": True}),
    )
    app = (
        create_app(
            settings,
            gateway=gateway,
            embedder=NoEmbedder(),  # type: ignore[arg-type]
            describer=NoDescriber(),  # type: ignore[arg-type]
        )
        if gateway is not None
        else create_app(settings)
    )
    with TestClient(app) as client:
        yield client


def _profile_id(client: TestClient) -> str:
    return str(client.get("/api/v1/profiles").json()[0]["id"])


def _course(client: TestClient) -> str:
    response = client.post("/api/v1/courses", json={"title": "Source selection"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _seed_source(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    data: bytes = ACCOUNT.encode(),
    filename: str = "/tmp/private/lesson.py",
    kind: str = "code",
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(data, session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind=kind,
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


def _seed_ready_unit(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    text: str,
    filename: str = "unsafe.py",
    unit_key: str = "code",
    kind: str = "code",
) -> tuple[str, str]:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(b"placeholder", session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind=kind,
            title=Path(filename).stem,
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
        starts = [0]
        index = 0
        data = encoded
        while index < len(data):
            if data[index] == 0x0A:
                starts.append(index + 1)
                index += 1
            elif data[index] == 0x0D:
                if index + 1 < len(data) and data[index + 1] == 0x0A:
                    index += 2
                else:
                    index += 1
                starts.append(index)
            else:
                index += 1
        session.add(
            SourceUnit(
                revision_id=revision.id,
                unit_key=unit_key,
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


def _preview(
    client: TestClient,
    session_id: str,
    *,
    material_id: str,
    revision_id: str,
    unit_key: str = "code",
    start_byte: int = 0,
    end_byte: int = 9,
    extra_input: dict[str, Any] | None = None,
) -> Any:
    input_payload: dict[str, Any] = {
        "kind": "source_selection",
        "material_id": material_id,
        "revision_id": revision_id,
        "unit_key": unit_key,
        "start_byte": start_byte,
        "end_byte": end_byte,
    }
    if extra_input:
        input_payload.update(extra_input)
    return client.post(
        "/api/v1/evidence/preview",
        json={
            "chat_session_id": session_id,
            "mode": "fresh",
            "intent": "ask",
            "input": input_payload,
            "retention": "excerpt",
            "question": "What does this line do?",
        },
    )


def _chat_session(client: TestClient) -> str:
    response = client.post("/api/v1/chat/sessions", json={"title": "Selection"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_preview_source_selection_server_resolves_quote_locator_digest(
    tmp_path: Path,
) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        data = ACCOUNT.encode()
        start = data.index(b"beta")
        end = data.index(b"\r\n", start)
        quote = ACCOUNT.encode()[start:end].decode()
        response = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=start,
            end_byte=end,
        )
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert str(tmp_path) not in response.text
        body = response.json()
        evidence = body["evidence"]
        assert evidence["source"] == "source_selection"
        assert evidence["existing_evidence_id"] is None
        assert evidence["safe_label"] == "lesson.py:2"
        assert evidence["quote"] == quote
        assert evidence["quote_bytes"] == len(quote.encode("utf-8"))
        assert evidence["retention"] == "excerpt"
        assert evidence["revision_key"] == hashlib.sha256(data).hexdigest()
        unit_digest = hashlib.sha256(ACCOUNT.encode()).hexdigest()
        assert evidence["source_digest"] == unit_digest
        assert evidence["source_digest"] != hashlib.sha256(quote.encode()).hexdigest()
        locator = evidence["locator"]
        assert locator["coordinate_space"] == "source"
        assert locator["format_id"] == "code"
        assert locator["revision_id"] == revision_id
        assert locator["revision_key"] == evidence["revision_key"]
        assert locator["unit_key"] == "code"
        assert locator["unit_kind"] == "code"
        assert locator["source_digest"] == unit_digest
        assert locator["start_byte"] == start
        assert locator["end_byte"] == end
        assert locator["line_start"] == 2
        assert locator["line_end"] == 3
        assert locator["column_start"] == 0
        assert "quote_mac" not in response.text
        assert "mac_key_version" not in response.text
        assert "private" not in response.text

        with app.state.session_factory() as db:
            revision = db.get(SourceRevision, revision_id)
            assert revision is not None
            assert revision.projection_status == "ready"
            unit = db.scalars(select(SourceUnit).where(SourceUnit.revision_id == revision_id)).one()
            assert unit.text == ACCOUNT
            assert unit.source_digest == unit_digest


def test_source_digest_is_unit_digest_range_invariant(tmp_path: Path) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        data = ACCOUNT.encode()
        second = data.index(b"beta")
        second_end = data.index(b"\r\n", second)
        first = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=0,
            end_byte=9,
        )
        rest = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=second,
            end_byte=second_end,
        )
        assert first.status_code == 200, first.text
        assert rest.status_code == 200, rest.text
        first_evidence = first.json()["evidence"]
        rest_evidence = rest.json()["evidence"]
        unit_digest = hashlib.sha256(ACCOUNT.encode()).hexdigest()
        assert first_evidence["source_digest"] == unit_digest
        assert rest_evidence["source_digest"] == unit_digest
        assert first_evidence["locator"]["source_digest"] == unit_digest
        assert rest_evidence["locator"]["source_digest"] == unit_digest
        assert (
            first_evidence["source_digest"]
            != hashlib.sha256(first_evidence["quote"].encode()).hexdigest()
        )


def test_client_quote_or_path_extra_fields_rejected(tmp_path: Path) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        for field, value in (
            ("quote", "forged quote"),
            ("label", "forged label"),
            ("locator", {"coordinate_space": "source"}),
            ("source_digest", "0" * 64),
            ("path", "/etc/passwd"),
            ("safe_label", "forged.py:1"),
        ):
            rejected = _preview(
                client,
                session_id,
                material_id=material_id,
                revision_id=revision_id,
                extra_input={field: value},
            )
            assert rejected.status_code == 422, (field, rejected.text)
            if field != "quote" and isinstance(value, str):
                assert value not in rejected.text

        source_selection = {
            "kind": "source_selection",
            "material_id": material_id,
            "revision_id": revision_id,
            "unit_key": "code",
            "start_byte": 0,
            "end_byte": 9,
        }
        for payload in (
            {"source_selection": {**source_selection, "quote": "forged"}},
            {"source_selection": {**source_selection, "label": "forged"}},
            {"source_selection": source_selection, "label": "client label"},
            {"source_selection": source_selection, "text": "both inputs"},
            {},
        ):
            response = client.post("/api/v1/evidence", json=payload)
            assert response.status_code == 422, (payload, response.text)
        with app.state.session_factory() as db:
            assert db.scalar(select(func.count()).select_from(StudyEvidence)) == 0

        created = client.post("/api/v1/evidence", json={"text": "plain paste still works"})
        assert created.status_code == 201, created.text
        empty = client.post("/api/v1/evidence", json={"text": ""})
        assert empty.status_code == 422
        assert empty.headers.get("cache-control") == "no-store"
        assert empty.headers.get("pragma") == "no-cache"


def test_stale_revision_and_invalid_range_409_422(tmp_path: Path) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        data = ACCOUNT.encode()
        emoji_start = data.index("\U0001f600".encode())
        crlf_start = data.index(b"\r\n")
        for start, end in (
            (0, 0),
            (0, len(data) + 1),
            (-1, 4),
            (emoji_start + 1, emoji_start + 4),
            (crlf_start + 1, crlf_start + 4),
            (4, 3),
        ):
            bad = _preview(
                client,
                session_id,
                material_id=material_id,
                revision_id=revision_id,
                start_byte=start,
                end_byte=end,
            )
            assert bad.status_code == 422, ((start, end), bad.text)
            assert bad.json()["detail"]["code"] == "invalid_source_range"
            assert bad.headers.get("pragma") == "no-cache"

        with app.state.session_factory() as db:
            material = db.get(Material, material_id)
            assert material is not None
            replacement = app.state.blobs.put(b"replacement = 1\n", session=db)
            material.blob_sha = replacement.sha256
            db.commit()
        stale = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=0,
            end_byte=9,
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "source_revision_stale"
        assert stale.headers.get("pragma") == "no-cache"


def test_selection_cap_and_unsafe_text_typed_errors(tmp_path: Path) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        session_id = _chat_session(client)
        oversized_data = ("a" * (SOURCE_UNIT_SLICE_MAX_BYTES + 100)).encode()
        material_id, revision_id = _seed_source(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=oversized_data,
            filename="big.py",
        )
        too_large = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=0,
            end_byte=SOURCE_UNIT_SLICE_MAX_BYTES + 1,
        )
        assert too_large.status_code == 413, too_large.text
        assert too_large.json()["detail"]["code"] == "evidence_too_large"

        unsafe_material, unsafe_revision = _seed_ready_unit(
            app,
            profile_id=profile_id,
            course_id=course_id,
            text="a\u202eb",
            filename="\u202eevil\n" + ("x" * 400) + ".py",
        )
        unsafe = _preview(
            client,
            session_id,
            material_id=unsafe_material,
            revision_id=unsafe_revision,
            start_byte=0,
            end_byte=len("a\u202eb".encode()),
        )
        assert unsafe.status_code == 422, unsafe.text
        assert unsafe.json()["detail"]["code"] == "validation_error"
        assert "\u202e" not in unsafe.text

        label_material, label_revision = _seed_source(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=b"print(1)\n",
            filename=("\u202e" + "n" * 400 + ".py"),
        )
        label = _preview(
            client,
            session_id,
            material_id=label_material,
            revision_id=label_revision,
            start_byte=0,
            end_byte=5,
        )
        assert label.status_code == 200, label.text
        safe_label = label.json()["evidence"]["safe_label"]
        assert len(safe_label) <= 300
        assert "\u202e" not in safe_label
        assert "\n" not in safe_label


def test_pending_revision_lazy_projection_and_busy_conflict(tmp_path: Path) -> None:
    reset_projection_gate()
    try:
        with _selection_client(tmp_path) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = _profile_id(client)
            course_id = _course(client)
            material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
            session_id = _chat_session(client)
            assert source_service_module._PROJECTION_GATE.try_acquire(profile_id)
            try:
                busy = _preview(
                    client,
                    session_id,
                    material_id=material_id,
                    revision_id=revision_id,
                )
            finally:
                source_service_module._PROJECTION_GATE.release(profile_id)
            assert busy.status_code == 503, busy.text
            assert busy.json()["detail"]["code"] == "projection_busy"
            assert busy.headers.get("pragma") == "no-cache"
            with app.state.session_factory() as db:
                assert list(db.scalars(select(SourceUnit))) == []
            ready = _preview(
                client,
                session_id,
                material_id=material_id,
                revision_id=revision_id,
            )
            assert ready.status_code == 200, ready.text
            assert ready.json()["evidence"]["quote"] == "alpha = 1"
            with app.state.session_factory() as db:
                units = list(db.scalars(select(SourceUnit)))
                assert len(units) == 1
                assert units[0].text == ACCOUNT

            refused_material, refused_revision = _seed_source(
                app,
                profile_id=profile_id,
                course_id=course_id,
                data=b"binary\x00payload",
                filename="bad.py",
            )
            refused = _preview(
                client,
                session_id,
                material_id=refused_material,
                revision_id=refused_revision,
            )
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["code"] == "source_refused"
            with app.state.session_factory() as db:
                assert (
                    db.scalar(
                        select(func.count())
                        .select_from(SourceUnit)
                        .where(SourceUnit.revision_id == refused_revision)
                    )
                    == 0
                )
    finally:
        reset_projection_gate()


def test_feature_disabled_and_hidden_404_source_selection(tmp_path: Path) -> None:
    with _selection_client(tmp_path, flags={}) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        disabled = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
        )
        assert disabled.status_code == 503, disabled.text
        assert disabled.json()["detail"]["code"] == "feature_disabled"
        assert disabled.headers.get("cache-control") == "no-store"
        assert disabled.headers.get("pragma") == "no-cache"

        malformed = _preview(
            client,
            session_id,
            material_id="not-a-uuid",
            revision_id=revision_id,
        )
        assert malformed.status_code == 404
        assert malformed.json()["detail"]["code"] == "material_not_found"
        assert "not-a-uuid" not in malformed.text
        assert malformed.headers.get("pragma") == "no-cache"

        with app.state.session_factory() as db:
            user = User(email="foreign-source@test.local", password_hash=None)
            db.add(user)
            db.flush()
            profile = Profile(user_id=user.id, name="Foreign", is_default=True)
            db.add(profile)
            db.flush()
            course = Course(profile_id=profile.id, title="Foreign")
            db.add(course)
            db.flush()
            blob = app.state.blobs.put(b"foreign = 1\n", session=db)
            material = Material(
                profile_id=profile.id,
                course_id=course.id,
                kind="code",
                title="Foreign",
                filename="foreign.py",
                blob_sha=blob.sha256,
                status="ready",
            )
            db.add(material)
            db.flush()
            revision = record_material_revision(db, material=material, blob_sha=blob.sha256)
            assert revision is not None
            db.commit()
            foreign_material_id = material.id
            foreign_revision_id = revision.id
        foreign_material = _preview(
            client,
            session_id,
            material_id=foreign_material_id,
            revision_id=foreign_revision_id,
        )
        assert foreign_material.status_code == 404
        assert foreign_material.json()["detail"]["code"] == "material_not_found"
        assert foreign_material_id not in foreign_material.text
        foreign_revision = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=foreign_revision_id,
        )
        assert foreign_revision.status_code == 404
        assert foreign_revision.json()["detail"]["code"] == "source_not_found"


def test_manual_evidence_source_selection_persists_revision_v2_locator(
    tmp_path: Path,
) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        selection = {
            "kind": "source_selection",
            "material_id": material_id,
            "revision_id": revision_id,
            "unit_key": "code",
            "start_byte": 0,
            "end_byte": 9,
        }
        created = client.post(
            "/api/v1/evidence",
            json={
                "source_selection": selection,
                "client_operation_id": "source-selection-op-1",
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["evidence_kind"] == "material"
        assert body["format_id"] == "code"
        assert body["material_id"] == material_id
        assert body["revision_id"] == revision_id
        assert body["safe_label"] == "lesson.py:1"
        assert body["quote"] == "alpha = 1"
        assert body["verification_state"] == "exact"
        assert body["locator_schema_version"] == 2
        assert body["locator"]["coordinate_space"] == "source"
        assert body["locator"]["source_digest"] == hashlib.sha256(ACCOUNT.encode()).hexdigest()
        assert body["locator"]["revision_key"] == hashlib.sha256(ACCOUNT.encode()).hexdigest()
        assert "quote_mac" not in created.text
        assert "mac_key_version" not in created.text
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, body["id"])
            assert row is not None
            assert row.quote_mac is not None
            assert row.mac_key_version == "v1"
            assert verify_quote_text(row.quote or "", row.quote_mac, row.mac_key_version or "")
            assert row.quote_mac != hashlib.sha256(b"alpha = 1").hexdigest()
            ledger = db.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "source-selection-op-1"
                )
            )
            assert ledger is not None
            assert ledger.result_id == row.id
            assert ledger.request_digest != hashlib.sha256(b"alpha = 1").hexdigest()

        replay = client.post(
            "/api/v1/evidence",
            json={
                "source_selection": selection,
                "client_operation_id": "source-selection-op-1",
            },
        )
        assert replay.status_code == 201, replay.text
        assert replay.json()["id"] == body["id"]
        conflict = client.post(
            "/api/v1/evidence",
            json={
                "source_selection": {**selection, "end_byte": 5},
                "client_operation_id": "source-selection-op-1",
            },
        )
        assert conflict.status_code == 409, conflict.text


def test_source_evidence_retention_excerpt_reference_only_redacted(
    tmp_path: Path,
) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        selection = {
            "kind": "source_selection",
            "material_id": material_id,
            "revision_id": revision_id,
            "unit_key": "code",
            "start_byte": 0,
            "end_byte": 9,
        }
        excerpt = client.post("/api/v1/evidence", json={"source_selection": selection})
        assert excerpt.status_code == 201, excerpt.text
        evidence_id = excerpt.json()["id"]
        reference = client.patch(
            f"/api/v1/evidence/{evidence_id}/retention",
            json={"retention": "reference_only"},
        )
        assert reference.status_code == 200, reference.text
        ref_body = reference.json()
        assert ref_body["retention"] == "reference_only"
        assert ref_body["quote"] is None
        assert ref_body["quote_bytes"] == 0
        assert ref_body["verification_state"] is None
        assert ref_body["locator_schema_version"] == 2
        assert ref_body["locator"]["coordinate_space"] == "source"
        assert "quote_mac" not in reference.text
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            assert row.quote is None
            assert row.quote_mac is None
            assert row.mac_key_version is None
            assert row.locator is not None
        redacted = client.patch(
            f"/api/v1/evidence/{evidence_id}/retention",
            json={"retention": "redacted"},
        )
        assert redacted.status_code == 200, redacted.text
        red_body = redacted.json()
        assert red_body["retention"] == "redacted"
        assert red_body["quote"] is None
        assert red_body["locator"] is None
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            assert row.quote is None
            assert row.locator is None
            assert row.quote_mac is None
            assert row.mac_key_version is None

        direct_reference = client.post(
            "/api/v1/evidence",
            json={"source_selection": selection, "retention": "reference_only"},
        )
        assert direct_reference.status_code == 201, direct_reference.text
        assert direct_reference.json()["quote"] is None
        assert direct_reference.json()["locator"]["coordinate_space"] == "source"
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, direct_reference.json()["id"])
            assert row is not None
            assert row.quote_mac is None
            assert row.mac_key_version is None
        direct_redacted = client.post(
            "/api/v1/evidence",
            json={"source_selection": selection, "retention": "redacted"},
        )
        assert direct_redacted.status_code == 201, direct_redacted.text
        assert direct_redacted.json()["locator"] is None
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, direct_redacted.json()["id"])
            assert row is not None
            assert row.quote is None
            assert row.locator is None
            assert row.quote_mac is None
            assert row.mac_key_version is None


def _send_source_selection(
    client: TestClient,
    session_id: str,
    *,
    token: str,
    material_id: str,
    revision_id: str,
    start_byte: int = 0,
    end_byte: int = 9,
    content: str = "What does this line do?",
) -> Any:
    return client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        json={
            "content": content,
            "mode": "fresh",
            "intent": "ask",
            "input": {
                "kind": "source_selection",
                "material_id": material_id,
                "revision_id": revision_id,
                "unit_key": "code",
                "start_byte": start_byte,
                "end_byte": end_byte,
            },
            "retention": "excerpt",
            "approval_token": token,
        },
    )


def test_chat_send_source_selection_persists_evidence_and_turn_binds_sel(
    tmp_path: Path,
) -> None:
    gateway = ScriptedGateway(["Answer."])
    with _selection_client(
        tmp_path, gateway=gateway, flags={"source_code_enabled": True}
    ) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        preview = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
        )
        assert preview.status_code == 200, preview.text
        token = preview.json()["approval_token"]
        assert token is not None
        sent = _send_source_selection(
            client,
            session_id,
            token=token,
            material_id=material_id,
            revision_id=revision_id,
        )
        assert sent.status_code == 200, sent.text
        body = sent.json()
        message_id = body["user_message"]["id"]
        links = body["user_message"]["evidence"]
        assert len(links) == 1
        assert links[0]["handle"] == "sel"
        assert links[0]["ordinal"] == 0
        evidence = links[0]["evidence"]
        assert evidence["evidence_kind"] == "material"
        assert evidence["format_id"] == "code"
        assert evidence["material_id"] == material_id
        assert evidence["revision_id"] == revision_id
        assert evidence["quote"] == "alpha = 1"
        assert evidence["locator_schema_version"] == 2
        assert evidence["locator"]["coordinate_space"] == "source"
        assert evidence["safe_label"] == "lesson.py:1"
        assert "quote_mac" not in sent.text
        assert "mac_key_version" not in sent.text
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence["id"])
            assert row is not None
            assert row.quote_mac is not None
            assert row.mac_key_version == "v1"
            assert row.evidence_kind == "material"
            assert row.revision_id == revision_id
            assert verify_quote_text(row.quote or "", row.quote_mac, row.mac_key_version or "")
            links_rows = list(db.scalars(select(ChatMessageEvidence)))
            assert [(link.message_id, link.handle) for link in links_rows] == [(message_id, "sel")]
            message = db.get(ChatMessage, message_id)
            chat_session = db.get(ChatSession, session_id)
            assert message is not None and chat_session is not None
            validate_turn_evidence(db, message=message, chat_session=chat_session)


def test_chat_send_source_selection_stale_revision_409_source_revision_stale(
    tmp_path: Path,
) -> None:
    gateway = ScriptedGateway(["Answer."])
    with _selection_client(
        tmp_path, gateway=gateway, flags={"source_code_enabled": True}
    ) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        preview = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
        )
        assert preview.status_code == 200, preview.text
        token = preview.json()["approval_token"]
        assert token is not None
        with app.state.session_factory() as db:
            material = db.get(Material, material_id)
            assert material is not None
            replacement = app.state.blobs.put(b"replacement = 1\n", session=db)
            material.blob_sha = replacement.sha256
            db.commit()
        stale = _send_source_selection(
            client,
            session_id,
            token=token,
            material_id=material_id,
            revision_id=revision_id,
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "source_revision_stale"
        assert stale.headers.get("pragma") == "no-cache"
        with app.state.session_factory() as db:
            assert db.scalar(select(func.count()).select_from(StudyEvidence)) == 0
            assert db.scalar(select(func.count()).select_from(ChatMessageEvidence)) == 0


def test_chat_send_source_selection_tampered_range_approval_stale(
    tmp_path: Path,
) -> None:
    gateway = ScriptedGateway(["Answer."])
    with _selection_client(
        tmp_path, gateway=gateway, flags={"source_code_enabled": True}
    ) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        preview = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=0,
            end_byte=9,
        )
        assert preview.status_code == 200, preview.text
        token = preview.json()["approval_token"]
        assert token is not None
        tampered = _send_source_selection(
            client,
            session_id,
            token=token,
            material_id=material_id,
            revision_id=revision_id,
            start_byte=0,
            end_byte=5,
        )
        assert tampered.status_code == 409, tampered.text
        assert tampered.json()["detail"]["code"] == "approval_stale"
        with app.state.session_factory() as db:
            assert db.scalar(select(func.count()).select_from(StudyEvidence)) == 0


def test_turn_validation_v2_source_selection_requires_mac_and_current_revision(
    tmp_path: Path,
) -> None:
    with _selection_client(tmp_path) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        created = client.post(
            "/api/v1/evidence",
            json={
                "source_selection": {
                    "kind": "source_selection",
                    "material_id": material_id,
                    "revision_id": revision_id,
                    "unit_key": "code",
                    "start_byte": 0,
                    "end_byte": 9,
                }
            },
        )
        assert created.status_code == 201, created.text
        evidence_id = created.json()["id"]
        session_id = _chat_session(client)
        legacy_session_id = _chat_session(client)
        with app.state.session_factory() as db:
            chat_session = db.get(ChatSession, session_id)
            legacy_chat_session = db.get(ChatSession, legacy_session_id)
            assert chat_session is not None and legacy_chat_session is not None
            message = ChatMessage(
                session_id=session_id,
                profile_id=profile_id,
                role="user",
                blocks=[{"type": "text", "md": "Question"}],
                intent="ask",
            )
            db.add(message)
            db.flush()
            db.add(
                ChatMessageEvidence(
                    profile_id=profile_id,
                    message_id=message.id,
                    evidence_id=evidence_id,
                    ordinal=0,
                    handle="sel",
                )
            )
            legacy_evidence = StudyEvidence(
                profile_id=profile_id,
                evidence_kind="material",
                safe_label="Legacy selection",
                retention="excerpt",
                quote="legacy quote",
                quote_mac=None,
                mac_key_version=None,
                locator_schema_version=1,
                locator={"coordinate_space": "chunk", "chunk_id": "legacy-chunk"},
                created_via="study_ui",
            )
            db.add(legacy_evidence)
            db.flush()
            legacy_message = ChatMessage(
                session_id=legacy_session_id,
                profile_id=profile_id,
                role="user",
                blocks=[{"type": "text", "md": "Legacy question"}],
                intent="ask",
            )
            db.add(legacy_message)
            db.flush()
            db.add(
                ChatMessageEvidence(
                    profile_id=profile_id,
                    message_id=legacy_message.id,
                    evidence_id=legacy_evidence.id,
                    ordinal=0,
                    handle="sel",
                )
            )
            db.commit()
            message_id = message.id
            legacy_message_id = legacy_message.id
            legacy_evidence_id = legacy_evidence.id

        with app.state.session_factory() as db:
            message = db.get(ChatMessage, message_id)
            chat_session = db.get(ChatSession, session_id)
            legacy_message = db.get(ChatMessage, legacy_message_id)
            legacy_chat_session = db.get(ChatSession, legacy_session_id)
            assert (
                message is not None
                and chat_session is not None
                and legacy_message is not None
                and legacy_chat_session is not None
            )
            validate_turn_evidence(db, message=message, chat_session=chat_session)
            validate_turn_evidence(db, message=legacy_message, chat_session=legacy_chat_session)

        def expect_invalid() -> None:
            with app.state.session_factory() as db:
                message = db.get(ChatMessage, message_id)
                chat_session = db.get(ChatSession, session_id)
                assert message is not None and chat_session is not None
                with pytest.raises(ApprovalStale):
                    validate_turn_evidence(db, message=message, chat_session=chat_session)

        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            original_quote = row.quote
            original_mac = row.quote_mac
            original_version = row.mac_key_version
            original_locator = copy.deepcopy(row.locator)
            row.quote_mac = None
            db.commit()
        expect_invalid()
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            row.quote_mac = original_mac
            row.mac_key_version = None
            db.commit()
        expect_invalid()
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            row.mac_key_version = original_version
            row.quote = "alpha = 2"
            db.commit()
        expect_invalid()
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            row.quote = original_quote
            assert isinstance(original_locator, dict)
            row.locator = {**original_locator, "end_byte": 5}
            db.commit()
        expect_invalid()
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            row.locator = original_locator
            material = db.get(Material, material_id)
            assert material is not None
            replacement = app.state.blobs.put(b"replacement = 1\n", session=db)
            material.blob_sha = replacement.sha256
            db.commit()
        expect_invalid()
        with app.state.session_factory() as db:
            legacy_row = db.get(StudyEvidence, legacy_evidence_id)
            assert legacy_row is not None
            assert legacy_row.quote_mac is None


def test_v2_source_selection_approval_not_required_to_have_chunk_id_verifies_mac_revision(
    tmp_path: Path,
) -> None:
    gateway = ScriptedGateway(["Answer."])
    with _selection_client(
        tmp_path, gateway=gateway, flags={"source_code_enabled": True}
    ) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = _profile_id(client)
        course_id = _course(client)
        material_id, revision_id = _seed_source(app, profile_id=profile_id, course_id=course_id)
        session_id = _chat_session(client)
        preview = _preview(
            client,
            session_id,
            material_id=material_id,
            revision_id=revision_id,
        )
        token = preview.json()["approval_token"]
        assert token is not None
        sent = _send_source_selection(
            client,
            session_id,
            token=token,
            material_id=material_id,
            revision_id=revision_id,
        )
        assert sent.status_code == 200, sent.text
        message_id = sent.json()["user_message"]["id"]
        with app.state.session_factory() as db:
            message = db.get(ChatMessage, message_id)
            chat_session = db.get(ChatSession, session_id)
            assert message is not None and chat_session is not None
            evidence = db.scalar(
                select(StudyEvidence).where(StudyEvidence.material_id == material_id)
            )
            assert evidence is not None
            assert evidence.locator is not None
            assert evidence.locator.get("chunk_id") is None
            assert evidence.locator.get("coordinate_space") == "source"
            assert evidence.quote_mac is not None
            validate_turn_evidence(db, message=message, chat_session=chat_session)
            evidence.quote_mac = "0" * 64
            db.commit()
            with pytest.raises(Exception, match="approved selection evidence is invalid"):
                validate_turn_evidence(db, message=message, chat_session=chat_session)
