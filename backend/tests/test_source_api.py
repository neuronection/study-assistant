import asyncio
import base64
import hashlib
import json
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.domain.models import (
    Blob,
    Course,
    Material,
    Profile,
    SourceRevision,
    SourceUnit,
    User,
)

# (Course is used by _foreign_material; Blob by _seed_material)
from app.main import create_app
from app.services.source import service as source_service_module
from app.services.source.errors import ProjectionBusy, SourceFeatureDisabled, SourceNotFound
from app.services.source.limits import SOURCE_UNIT_SLICE_MAX_BYTES
from app.services.source.projectors.code import project_code
from app.services.source.service import SourceService, reset_projection_gate


@contextmanager
def _source_client(**flags: Any) -> Iterator[TestClient]:
    tmp = Path(tempfile.mkdtemp(prefix="sa-source-api-"))
    settings = Settings(data_dir=tmp, log_level="WARNING", **flags)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _course(client: TestClient) -> str:
    response = client.post("/api/v1/courses", json={"title": "Sources"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _seed_material(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    kind: str = "code",
    filename: str = "sample.py",
    data: bytes = b"print(1)\n",
    size_override: int | None = None,
) -> str:
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(data, session=session)
        if size_override is not None:
            row = session.get(Blob, blob.sha256)
            assert row is not None
            row.size = size_override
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
        session.commit()
        return str(material.id)


def _wait_ready(client: TestClient, material_id: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/materials/{material_id}")
        if detail.status_code == 200 and detail.json()["material"]["status"] in ("ready", "failed"):
            assert detail.json()["material"]["status"] == "ready"
            return
        time.sleep(0.05)
    raise AssertionError("material never became ready")


def _foreign_material(app: FastAPI) -> str:
    with app.state.session_factory() as session:
        user = User(email=f"foreign-{uuid.uuid4().hex[:8]}@test.local", password_hash=None)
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
            title="Foreign code",
            filename="foreign.py",
            status="ready",
        )
        session.add(material)
        session.commit()
        return str(material.id)


def test_source_get_hidden_404_foreign_malformed_no_store_and_no_paths() -> None:
    with _source_client(source_code_enabled=True) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)

        malformed = client.get("/api/v1/materials/not-a-uuid/source")
        assert malformed.status_code == 404
        assert malformed.json()["detail"]["code"] == "material_not_found"
        assert "not-a-uuid" not in malformed.text
        assert malformed.headers.get("cache-control") == "no-store"
        assert malformed.headers.get("pragma") == "no-cache"

        foreign_id = _foreign_material(app)
        foreign = client.get(f"/api/v1/materials/{foreign_id}/source")
        assert foreign.status_code == 404
        assert foreign.json()["detail"]["code"] == "material_not_found"
        assert foreign_id not in foreign.text
        assert foreign.headers.get("cache-control") == "no-store"
        assert foreign.headers.get("pragma") == "no-cache"

        txt = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("notes.txt", b"plain", "text/plain")},
        )
        assert txt.status_code == 200, txt.text
        txt_id = txt.json()["material"]["id"]
        non_source = client.get(f"/api/v1/materials/{txt_id}/source")
        assert non_source.status_code == 404
        assert non_source.json()["detail"]["code"] == "source_not_found"
        assert non_source.headers.get("cache-control") == "no-store"
        assert non_source.headers.get("pragma") == "no-cache"

        code_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=b"print('hi')\n",
        )
        summary = client.get(f"/api/v1/materials/{code_id}/source")
        assert summary.status_code == 200, summary.text
        missing_unit = client.get(f"/api/v1/materials/{code_id}/source/units/nope")
        assert missing_unit.status_code == 404
        assert missing_unit.json()["detail"]["code"] == "source_not_found"
        assert "nope" not in missing_unit.text
        assert missing_unit.headers.get("cache-control") == "no-store"
        assert missing_unit.headers.get("pragma") == "no-cache"


def test_source_flags_default_false_and_independent_503_after_ownership() -> None:
    with _source_client() as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        accepted = client.get("/api/v1/materials/accepted").json()
        assert ".py" not in accepted["suffixes"]
        assert ".ipynb" not in accepted["suffixes"]

        refused = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("secret-name.py", b"print(1)\n", "text/x-python")},
        )
        assert refused.status_code == 503
        assert refused.json()["detail"]["code"] == "feature_disabled"
        assert "secret-name.py" not in refused.text
        assert refused.headers.get("cache-control") == "no-store"
        with app.state.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Material)) == 0
            assert session.scalar(select(func.count()).select_from(Blob)) == 0

        ipynb = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("lesson.ipynb", b"{}", "application/json")},
        )
        assert ipynb.status_code == 503
        assert ipynb.json()["detail"]["code"] == "feature_disabled"
        assert ipynb.json()["detail"].get("reason") != "unsupported_type"
        assert "lesson.ipynb" not in ipynb.text
        with app.state.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Material)) == 0
            assert session.scalar(select(func.count()).select_from(Blob)) == 0

        code_id = _seed_material(app, profile_id=profile_id, course_id=course_id)
        disabled = client.get(f"/api/v1/materials/{code_id}/source")
        assert disabled.status_code == 503
        assert disabled.json()["detail"]["code"] == "feature_disabled"
        assert disabled.headers.get("cache-control") == "no-store"
        assert disabled.headers.get("pragma") == "no-cache"
        disabled_unit = client.get(f"/api/v1/materials/{code_id}/source/units/code")
        assert disabled_unit.status_code == 503
        assert disabled_unit.json()["detail"]["code"] == "feature_disabled"

        foreign_id = _foreign_material(app)
        foreign = client.get(f"/api/v1/materials/{foreign_id}/source")
        assert foreign.status_code == 404
        assert foreign.json()["detail"]["code"] == "material_not_found"

    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        accepted = client.get("/api/v1/materials/accepted").json()
        assert ".py" not in accepted["suffixes"]
        refused = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("still-disabled.py", b"print(1)\n", "text/x-python")},
        )
        assert refused.status_code == 503
        code_id = _seed_material(app, profile_id=profile_id, course_id=course_id)
        assert client.get(f"/api/v1/materials/{code_id}/source").status_code == 503

    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        accepted = client.get("/api/v1/materials/accepted").json()
        assert ".py" in accepted["suffixes"]
        assert ".ipynb" not in accepted["suffixes"]
        notebook_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            kind="notebook",
            filename="lesson.ipynb",
            data=b"{}",
        )
        independent = client.get(f"/api/v1/materials/{notebook_id}/source")
        assert independent.status_code == 503
        assert independent.json()["detail"]["code"] == "feature_disabled"


def test_unit_slice_bounds_utf8_alignment_eof_empty_count_cap_invalid_cursor_crlf_boundary() -> (
    None
):
    content = "# a\r\nx = '\U0001f600'\r\n"
    data = content.encode()
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            filename="sample.py",
            data=data,
        )
        summary_response = client.get(f"/api/v1/materials/{material_id}/source")
        assert summary_response.status_code == 200, summary_response.text
        assert summary_response.headers.get("cache-control") == "no-store"
        assert summary_response.headers.get("pragma") == "no-cache"
        summary = summary_response.json()
        assert summary["material_id"] == material_id
        assert summary["format_id"] == "code"
        assert summary["projector_version"] == "1"
        assert summary["projection_status"] == "ready"
        assert summary["refusal_code"] is None
        assert summary["truncated"] is False
        assert summary["capabilities"] == {
            "read_only": True,
            "selection": True,
            "outputs_hidden": False,
            "symbols": True,
        }
        assert len(summary["units"]) == 1
        unit = summary["units"][0]
        assert unit["unit_key"] == "code"
        assert unit["ordinal"] == 0
        assert unit["kind"] == "code"
        assert unit["unit_kind"] == "code"
        assert unit["bytes"] == len(data)
        assert unit["line_count"] == 3
        revision_id = summary["revision_id"]
        assert summary["revision_key"] == hashlib.sha256(data).hexdigest()

        whole = client.get(f"/api/v1/materials/{material_id}/source/units/code")
        assert whole.status_code == 200, whole.text
        piece = whole.json()
        assert piece["text"] == content
        assert piece["eof"] is True
        assert piece["start_byte"] == 0
        assert piece["end_byte"] == len(data)
        assert piece["unit_byte_length"] == len(data)
        locator = piece["locator"]
        assert locator["coordinate_space"] == "source"
        assert locator["format_id"] == "code"
        assert locator["revision_id"] == revision_id
        assert locator["revision_key"] == summary["revision_key"]
        assert locator["unit_key"] == "code"
        assert locator["unit_kind"] == "code"
        assert locator["start_byte"] == 0 and locator["end_byte"] == len(data)
        assert locator["line_start"] == 1 and locator["line_end"] == 3
        assert locator["column_start"] == 0
        assert locator["column_end"] == len("x = '\U0001f600'".encode("utf-16-le")) // 2
        assert locator["start_utf16"] == 0
        assert locator["end_utf16"] == len(content.encode("utf-16-le")) // 2
        assert locator["source_digest"] == hashlib.sha256(data).hexdigest()

        small = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 3},
        ).json()
        assert small["text"] == "# a"
        assert small["eof"] is False
        assert small["start_byte"] == 0 and small["end_byte"] == 3
        assert small["locator"]["line_start"] == 1
        assert small["locator"]["line_end"] == 2
        assert small["locator"]["column_start"] == 0
        assert small["locator"]["column_end"] == 3
        assert small["locator"]["source_digest"] == locator["source_digest"]

        empty_eof = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": len(data), "count": 10},
        )
        assert empty_eof.status_code == 200, empty_eof.text
        empty = empty_eof.json()
        assert empty["text"] == ""
        assert empty["eof"] is True
        assert empty["start_byte"] == len(data) and empty["end_byte"] == len(data)
        assert empty["locator"] is None

        for params in (
            {"count": 0},
            {"count": SOURCE_UNIT_SLICE_MAX_BYTES + 1},
            {"start": len(data) + 1},
            {"start": 4},
            {"start": 0, "count": 4},
        ):
            bad = client.get(f"/api/v1/materials/{material_id}/source/units/code", params=params)
            assert bad.status_code == 422, (params, bad.text)
            assert bad.json()["detail"]["code"] == "invalid_source_range"
            assert bad.headers.get("cache-control") == "no-store"
            assert bad.headers.get("pragma") == "no-cache"
        emoji_start = data.index("\U0001f600".encode())
        split = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": emoji_start + 1, "count": 2},
        )
        assert split.status_code == 422
        assert split.json()["detail"]["code"] == "invalid_source_range"

        bad_cursor = client.get(
            f"/api/v1/materials/{material_id}/source", params={"cursor": "not-a-cursor"}
        )
        assert bad_cursor.status_code == 422
        assert bad_cursor.json()["detail"]["code"] == "invalid_cursor"
        assert bad_cursor.headers.get("pragma") == "no-cache"
        foreign_cursor = (
            base64.urlsafe_b64encode(json.dumps({"r": str(uuid.uuid4()), "a": 0}).encode())
            .decode()
            .rstrip("=")
        )
        foreign = client.get(
            f"/api/v1/materials/{material_id}/source", params={"cursor": foreign_cursor}
        )
        assert foreign.status_code == 422
        assert foreign.json()["detail"]["code"] == "invalid_cursor"
        valid_cursor = (
            base64.urlsafe_b64encode(json.dumps({"r": revision_id, "a": 0}).encode())
            .decode()
            .rstrip("=")
        )
        after = client.get(
            f"/api/v1/materials/{material_id}/source", params={"cursor": valid_cursor}
        )
        assert after.status_code == 200
        assert after.json()["units"] == []
        assert after.json()["next_cursor"] is None

        for limit in (0, 201):
            invalid_limit = client.get(
                f"/api/v1/materials/{material_id}/source", params={"limit": limit}
            )
            assert invalid_limit.status_code == 422
            assert invalid_limit.json()["detail"]["code"] == "invalid_limit"


def test_concurrent_first_get_semaphore_busy_no_partial_units(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_projection_gate()
    try:
        with _source_client(source_code_enabled=True) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            data = b"print('busy')\n"
            material_id = _seed_material(
                app,
                profile_id=profile_id,
                course_id=course_id,
                data=data,
            )
            started = threading.Event()
            release = threading.Event()

            def blocking(data: bytes, *, filename: str) -> list[Any]:
                started.set()
                assert release.wait(15)
                return project_code(data, filename=filename)

            monkeypatch.setattr(
                source_service_module,
                "projector_for",
                lambda *_args, **_kwargs: blocking,
            )

            async def scenario() -> tuple[Any, Any]:
                def get_material(session: Session) -> Material:
                    material = session.get(Material, material_id)
                    assert material is not None
                    return material

                async def first() -> Any:
                    with app.state.session_factory() as session:
                        service = SourceService(
                            session, app.state.blobs, settings=app.state.settings
                        )
                        result = await service.get_source_summary(
                            profile_id=profile_id,
                            material=get_material(session),
                        )
                        session.commit()
                        return result

                async def second() -> Any:
                    with app.state.session_factory() as session:
                        service = SourceService(
                            session, app.state.blobs, settings=app.state.settings
                        )
                        return await service.get_source_summary(
                            profile_id=profile_id,
                            material=get_material(session),
                        )

                task = asyncio.create_task(first())
                await asyncio.to_thread(started.wait, 5)
                assert started.is_set()
                # The metadata/pending-revision transaction is committed before
                # the untrusted projector runs, so a concurrent writer commits
                # instead of blocking behind a held SQLite write lock.
                with app.state.session_factory() as writer:
                    writer.execute(text("PRAGMA busy_timeout=500"))
                    writer.add(Course(profile_id=profile_id, title="Concurrent writer"))
                    writer.commit()
                with pytest.raises(ProjectionBusy):
                    await asyncio.wait_for(second(), 2)
                with app.state.session_factory() as session:
                    rows = list(session.scalars(select(SourceUnit)))
                    assert rows == []
                release.set()
                summary = await task
                with app.state.session_factory() as session:
                    rows = list(session.scalars(select(SourceUnit)))
                    assert len(rows) == 1
                    assert rows[0].text == data.decode()
                return summary, rows

            summary, rows = asyncio.run(scenario())
            assert summary.projection_status == "ready"
            assert len(rows) == 1
    finally:
        reset_projection_gate()


def test_source_http_projection_busy_503_and_service_flag_gating() -> None:
    reset_projection_gate()
    try:
        with _source_client(source_code_enabled=True) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            data = b"print('gate')\n"
            material_id = _seed_material(
                app,
                profile_id=profile_id,
                course_id=course_id,
                data=data,
            )
            acquired = source_service_module._PROJECTION_GATE.try_acquire(profile_id)
            assert acquired
            try:
                busy = client.get(f"/api/v1/materials/{material_id}/source")
            finally:
                source_service_module._PROJECTION_GATE.release(profile_id)
            assert busy.status_code == 503, busy.text
            assert busy.json()["detail"]["code"] == "projection_busy"
            assert busy.headers.get("cache-control") == "no-store"
            assert busy.headers.get("pragma") == "no-cache"
            with app.state.session_factory() as session:
                assert session.scalars(select(SourceUnit)).all() == []
            ready = client.get(f"/api/v1/materials/{material_id}/source")
            assert ready.status_code == 200, ready.text
            assert ready.json()["projection_status"] == "ready"

            async def disabled_service_call() -> None:
                with app.state.session_factory() as session:
                    material = session.get(Material, material_id)
                    assert material is not None
                    service = SourceService(
                        session,
                        app.state.blobs,
                        settings=app.state.settings.model_copy(
                            update={"source_code_enabled": False}
                        ),
                    )
                    with pytest.raises(SourceFeatureDisabled):
                        await service.get_source_summary(
                            profile_id=profile_id,
                            material=material,
                        )

            asyncio.run(disabled_service_call())
    finally:
        reset_projection_gate()


@pytest.mark.parametrize("mode", ["ready", "refused", "delete_revision", "delete_material"])
def test_blocked_projection_rechecks_live_revision_state(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    reset_projection_gate()
    try:
        with _source_client(source_code_enabled=True) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            data = b"print('live')\n"
            material_id = _seed_material(
                app,
                profile_id=profile_id,
                course_id=course_id,
                data=data,
            )
            started = threading.Event()
            release = threading.Event()

            def blocking(data: bytes, *, filename: str) -> list[Any]:
                started.set()
                assert release.wait(15)
                return project_code(data, filename=filename)

            monkeypatch.setattr(
                source_service_module,
                "projector_for",
                lambda *_args, **_kwargs: blocking,
            )

            async def scenario() -> tuple[str, Any]:
                def get_material(session: Session) -> Material:
                    material = session.get(Material, material_id)
                    assert material is not None
                    return material

                async def first() -> Any:
                    with app.state.session_factory() as session:
                        service = SourceService(
                            session, app.state.blobs, settings=app.state.settings
                        )
                        result = await service.get_source_summary(
                            profile_id=profile_id,
                            material=get_material(session),
                        )
                        session.commit()
                        return result

                task = asyncio.create_task(first())
                await asyncio.to_thread(started.wait, 5)
                assert started.is_set()
                with app.state.session_factory() as external:
                    revision = external.scalars(
                        select(SourceRevision).where(SourceRevision.material_id == material_id)
                    ).one()
                    if mode == "ready":
                        revision.projection_status = "ready"
                        revision.refusal_code = None
                        revision.truncated = False
                        text = "external_ready\n"
                        encoded = text.encode()
                        external.add(
                            SourceUnit(
                                revision_id=revision.id,
                                unit_key="code",
                                profile_id=profile_id,
                                ordinal=0,
                                kind="code",
                                text=text,
                                byte_length=len(encoded),
                                source_digest=hashlib.sha256(encoded).hexdigest(),
                                line_starts=[0, len(encoded)],
                                line_count=2,
                            )
                        )
                    elif mode == "refused":
                        revision.projection_status = "refused"
                        revision.refusal_code = "unsafe_text"
                        revision.truncated = False
                    elif mode == "delete_revision":
                        external.delete(revision)
                    else:
                        material = external.get(Material, material_id)
                        assert material is not None
                        external.delete(material)
                    external.commit()
                release.set()
                try:
                    summary = await task
                except SourceNotFound:
                    return "not_found", None
                return str(summary.projection_status), summary

            status, summary = asyncio.run(scenario())
            with app.state.session_factory() as session:
                revisions = list(
                    session.scalars(
                        select(SourceRevision).where(SourceRevision.material_id == material_id)
                    )
                )
                units = list(session.scalars(select(SourceUnit)))
                material = session.get(Material, material_id)
            if mode == "ready":
                assert status == "ready"
                assert summary is not None
                assert summary.refusal_code is None
                assert len(units) == 1
                assert units[0].text == "external_ready\n"
                assert summary.units[0].bytes == len(b"external_ready\n")
            elif mode == "refused":
                assert status == "refused"
                assert summary is not None
                assert summary.refusal_code == "unsafe_text"
                assert units == []
                assert len(revisions) == 1
            elif mode == "delete_revision":
                assert status == "not_found"
                assert revisions == []
                assert units == []
                assert material is not None
            else:
                assert status == "not_found"
                assert revisions == []
                assert units == []
                assert material is None
    finally:
        reset_projection_gate()


def test_missing_tampered_units_lazy_reproject_identical_slice_digest_locator() -> None:
    content = "# title\r\nvalue = '\U0001f600'\r\nprint(value)\r\n"
    data = content.encode()
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        uploaded = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("lazy.py", data, "text/x-python")},
        )
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["material"]["id"]
        _wait_ready(client, material_id)

        first_summary = client.get(f"/api/v1/materials/{material_id}/source").json()
        revision_id = first_summary["revision_id"]
        first_slice = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 12},
        ).json()
        second_slice = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 3, "count": 10},
        ).json()
        assert first_slice["locator"]["source_digest"] == second_slice["locator"]["source_digest"]
        with app.state.session_factory() as session:
            stored = session.scalars(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            ).one()
            original_text = stored.text
            original_digest = stored.source_digest
            original_starts = list(stored.line_starts)

        with app.state.session_factory() as session:
            session.execute(delete(SourceUnit).where(SourceUnit.revision_id == revision_id))
            session.commit()
        reprojected = client.get(f"/api/v1/materials/{material_id}/source")
        assert reprojected.status_code == 200
        assert reprojected.json()["revision_id"] == revision_id
        assert reprojected.json()["projection_status"] == "ready"
        assert reprojected.json()["units"][0]["bytes"] == len(data)
        same_slice = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 12},
        ).json()
        assert same_slice == first_slice
        with app.state.session_factory() as session:
            stored = session.scalars(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            ).one()
            assert stored.text == original_text
            assert stored.source_digest == original_digest
            assert list(stored.line_starts) == original_starts

        with app.state.session_factory() as session:
            stored = session.scalars(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            ).one()
            stored.text = "TAMPERED"
            session.commit()
        tampered = client.get(f"/api/v1/materials/{material_id}/source")
        assert tampered.status_code == 200
        assert tampered.json()["projection_status"] == "ready"
        assert tampered.json()["units"][0]["bytes"] == len(data)
        tampered_slice = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 12},
        ).json()
        assert tampered_slice == first_slice
        with app.state.session_factory() as session:
            stored = session.scalars(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            ).one()
            assert stored.text == original_text
            assert stored.source_digest == original_digest


def test_unit_pagination_cursor_and_outputs_hidden_capability() -> None:
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        data = b"{}"
        with app.state.session_factory() as session:
            blob = app.state.blobs.put(data, session=session)
            material = Material(
                profile_id=profile_id,
                course_id=course_id,
                kind="notebook",
                title="Cells",
                filename="cells.ipynb",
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
            for ordinal, unit_key, text in (
                (0, "cell-0000", "a = 1\n"),
                (1, "cell-0001", "b = 2\n"),
            ):
                encoded = text.encode()
                session.add(
                    SourceUnit(
                        revision_id=revision.id,
                        unit_key=unit_key,
                        profile_id=profile_id,
                        ordinal=ordinal,
                        kind="notebook_code",
                        text=text,
                        byte_length=len(encoded),
                        source_digest=hashlib.sha256(encoded).hexdigest(),
                        line_starts=[0, len(encoded)],
                        line_count=2,
                    )
                )
            session.commit()
            material_id = material.id

        first = client.get(f"/api/v1/materials/{material_id}/source", params={"limit": 1})
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["capabilities"]["outputs_hidden"] is True
        assert first_body["capabilities"]["symbols"] is False
        assert [unit["unit_key"] for unit in first_body["units"]] == ["cell-0000"]
        assert first_body["next_cursor"] is not None
        second = client.get(
            f"/api/v1/materials/{material_id}/source",
            params={"limit": 1, "cursor": first_body["next_cursor"]},
        )
        assert second.status_code == 200, second.text
        second_body = second.json()
        assert [unit["unit_key"] for unit in second_body["units"]] == ["cell-0001"]
        assert second_body["next_cursor"] is None


def test_oversize_preload_refusal_and_notebook_capability_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _source_client(source_code_enabled=True, source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        oversized_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            filename="huge.py",
            data=b"print(1)\n",
            size_override=512 * 1024 + 1,
        )

        def forbidden_get(*args: object, **kwargs: object) -> bytes:
            raise AssertionError("oversized blob must never be loaded")

        original_get = app.state.blobs.get
        monkeypatch.setattr(app.state.blobs, "get", forbidden_get)
        summary = client.get(f"/api/v1/materials/{oversized_id}/source")
        assert summary.status_code == 200, summary.text
        body = summary.json()
        assert body["projection_status"] == "refused"
        assert body["refusal_code"] == "file_too_large"
        assert body["truncated"] is False
        assert body["units"] == []
        monkeypatch.setattr(app.state.blobs, "get", original_get)

        notebook_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            kind="notebook",
            filename="lesson.ipynb",
            data=b"{}",
        )
        notebook = client.get(f"/api/v1/materials/{notebook_id}/source")
        assert notebook.status_code == 200, notebook.text
        notebook_body = notebook.json()
        assert notebook_body["format_id"] == "notebook"
        assert notebook_body["projection_status"] == "refused"
        assert notebook_body["refusal_code"] == "malformed_notebook"
        assert notebook_body["capabilities"]["outputs_hidden"] is True
        assert notebook_body["capabilities"]["symbols"] is False

        js_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            filename="app.js",
            data=b"console.log('hi')\n",
        )
        js = client.get(f"/api/v1/materials/{js_id}/source")
        assert js.status_code == 200, js.text
        assert js.json()["capabilities"]["symbols"] is False
