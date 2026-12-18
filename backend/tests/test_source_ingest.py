# ruff: noqa: E501
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.core.config import Settings
from app.core.ids import hex_id
from app.domain.models import (
    Blob,
    Chunk,
    Course,
    Extraction,
    Job,
    Material,
    Profile,
    SourceRevision,
    SourceUnit,
    User,
)
from app.main import create_app
from app.pipelines.ingest import make_ingest_handler
from app.services.content.materials import detect_kind
from app.services.content.sources import SourcesService
from app.services.source.errors import SourceFeatureDisabled
from app.services.source.limits import (
    SOURCE_MAX_CODE_FILE_BYTES,
    SOURCE_MAX_NOTEBOOK_FILE_BYTES,
)
from app.storage.blobs import BlobStore


@contextmanager
def _source_client(**flags: Any) -> Iterator[TestClient]:
    tmp = Path(tempfile.mkdtemp(prefix="sa-source-ingest-"))
    settings = Settings(data_dir=tmp, log_level="WARNING", **flags)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _course(client: TestClient) -> str:
    response = client.post("/api/v1/courses", json={"title": "Ingest"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _wait_settled(client: TestClient, material_id: str) -> str:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/materials/{material_id}")
        if detail.status_code == 200 and detail.json()["material"]["status"] in ("ready", "failed"):
            return str(detail.json()["material"]["status"])
        time.sleep(0.05)
    raise AssertionError("material never settled")


def _seed_material(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    kind: str = "code",
    filename: str = "sample.py",
    data: bytes = b"print(1)\n",
    size_override: int | None = None,
    status: str = "pending",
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
            status=status,
        )
        session.add(material)
        session.commit()
        return str(material.id)


def _handler_result(
    app: FastAPI,
    *,
    material_id: str,
    settings_provider: Any,
    blobs: BlobStore | None = None,
) -> None:
    handler = make_ingest_handler(
        blobs or app.state.blobs,
        settings_provider=settings_provider,
    )
    job: Any = SimpleNamespace(id="source-job", payload={"material_id": material_id})
    with app.state.session_factory() as session:
        handler(session, job, lambda *args: None)


def test_code_upload_ready_ingest_extraction_no_failed() -> None:
    content = b"\xef\xbb\xbfdef answer():\r\n    return 42\r\n"
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        uploaded = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("answer.py", content, "text/x-python")},
        )
        assert uploaded.status_code == 200, uploaded.text
        body = uploaded.json()
        assert body["material"]["kind"] == "code"
        material_id = body["material"]["id"]
        with app.state.session_factory() as session:
            revision = session.scalars(
                select(SourceRevision).where(SourceRevision.material_id == material_id)
            ).one()
            assert revision.projection_status == "pending"
            assert revision.revision_key == hashlib.sha256(content).hexdigest()
            assert revision.format_id == "code"
        assert _wait_settled(client, material_id) == "ready"
        assert (
            client.get(f"/api/v1/materials/{material_id}").json()["material"]["status"] != "failed"
        )
        detail = client.get(f"/api/v1/materials/{material_id}").json()
        extraction = detail["extraction"]
        assert extraction is not None
        assert extraction["extractor"] == "source"
        assert extraction["markdown"] == "def answer():\r\n    return 42\r\n"
        with app.state.session_factory() as session:
            extraction_ids = list(
                session.scalars(select(Extraction.id).where(Extraction.material_id == material_id))
            )
            assert len(extraction_ids) == 1
            assert session.scalar(
                select(func.count())
                .select_from(Chunk)
                .where(Chunk.extraction_id.in_(extraction_ids))
            )


def test_source_upload_disabled_flag_503_no_material_blob_and_accepted_suffix_omitted() -> None:
    with _source_client() as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        accepted = client.get("/api/v1/materials/accepted").json()
        assert ".py" not in accepted["suffixes"]
        assert ".ipynb" not in accepted["suffixes"]
        response = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("hidden-name.py", b"print(1)\n", "text/x-python")},
        )
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "feature_disabled"
        assert "hidden-name.py" not in response.text
        with app.state.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Material)) == 0
            assert session.scalar(select(func.count()).select_from(Blob)) == 0
            assert session.scalar(select(func.count()).select_from(SourceRevision)) == 0


def _notebook_bytes(cells: list[dict[str, Any]], **extra: Any) -> bytes:
    document: dict[str, Any] = {"nbformat": 4, "cells": cells}
    document.update(extra)
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def test_ipynb_detected_and_unknown_suffix_unsupported_after_s2n() -> None:
    """S2-N activates `.ipynb`; the S2-BE-only rejection assertion belongs to
    the S2-BE lane, while truly unknown suffixes still reject cleanly as
    `unsupported_type`."""
    assert detect_kind("lesson.ipynb") == "notebook"
    with _source_client() as client:
        course_id = _course(client)
        response = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("archive.zip", b"PK", "application/zip")},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["reason"] == "unsupported_type"
        assert response.json()["detail"]["suffix"] == ".zip"


def test_ipynb_flag_false_refused_feature_disabled_after_s2n() -> None:
    with _source_client() as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        assert ".ipynb" not in client.get("/api/v1/materials/accepted").json()["suffixes"]
        response = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("lesson.ipynb", b"{}", "application/json")},
        )
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "feature_disabled"
        assert response.json()["detail"].get("reason") != "unsupported_type"
        assert "lesson.ipynb" not in response.text
        with app.state.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(Material)) == 0
            assert session.scalar(select(func.count()).select_from(Blob)) == 0
            assert session.scalar(select(func.count()).select_from(SourceRevision)) == 0
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        assert ".ipynb" in client.get("/api/v1/materials/accepted").json()["suffixes"]
        content = _notebook_bytes([{"cell_type": "code", "source": "print('enabled')\n"}])
        uploaded = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("lesson.ipynb", content, "application/json")},
        )
        assert uploaded.status_code == 200, uploaded.text
        body = uploaded.json()
        assert body["material"]["kind"] == "notebook"
        assert [warning["code"] for warning in body["warnings"]] == ["notebook_whole_file_upload"]
        material_id = body["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"
        with app.state.session_factory() as session:
            extraction = session.scalars(
                select(Extraction).where(Extraction.material_id == material_id)
            ).one()
            assert extraction.extractor == "source"
            assert extraction.markdown == "print('enabled')\n"


def test_code_reingest_disabled_flag_503() -> None:
    with _source_client() as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=b"print('stored')\n",
            status="ready",
        )
        response = client.post(f"/api/v1/materials/{material_id}/reingest")
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "feature_disabled"
        with app.state.session_factory() as session:
            ingest_jobs = list(session.scalars(select(Job).where(Job.type == "ingest")))
            assert ingest_jobs == []


def test_code_reingest_enabled_mode_rules_and_revision_hook() -> None:
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=b"print('stored')\n",
            status="ready",
        )
        ok = client.post(f"/api/v1/materials/{material_id}/reingest", json={"mode": "text"})
        assert ok.status_code == 200, ok.text
        with app.state.session_factory() as session:
            revisions = list(
                session.scalars(
                    select(SourceRevision).where(SourceRevision.material_id == material_id)
                )
            )
            assert len(revisions) == 1
            assert revisions[0].projection_status == "pending"
        denied = client.post(f"/api/v1/materials/{material_id}/reingest", json={"mode": "ocr"})
        assert denied.status_code == 422
        assert denied.json()["detail"]["code"] == "extraction_mode_not_applicable"
        assert "allowed" in denied.json()["detail"]["message"]
        assert _wait_settled(client, material_id) == "ready"


def test_ingest_flag_flip_leaves_pending_no_extraction() -> None:
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        data = b"print('flip')\n"
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=data,
            status="pending",
        )
        state = {"enabled": False}

        def provider() -> Settings:
            return cast(
                Settings,
                app.state.settings.model_copy(update={"source_code_enabled": state["enabled"]}),
            )

        _handler_result(app, material_id=material_id, settings_provider=provider)
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            assert material.status == "pending"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Extraction)
                    .where(Extraction.material_id == material_id)
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(Chunk)) == 0
            assert (
                session.scalar(
                    text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                    {"id": hex_id(material_id)},
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(SourceUnit)) == 0

        state["enabled"] = True
        _handler_result(app, material_id=material_id, settings_provider=provider)
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            assert material.status == "ready"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Extraction)
                    .where(Extraction.material_id == material_id)
                )
                == 1
            )
            assert session.scalar(select(func.count()).select_from(SourceUnit)) == 0


def test_source_oversize_preload_check_before_blobs_get_no_extraction_chunks_fts() -> None:
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=b"print('small representation')\n",
            size_override=SOURCE_MAX_CODE_FILE_BYTES + 1,
            status="pending",
        )
        calls: list[str] = []

        class GuardedBlobs:
            def get(self, sha256: str) -> bytes | None:
                calls.append(sha256)
                raise AssertionError("oversized source blob must never be loaded")

        _handler_result(
            app,
            material_id=material_id,
            settings_provider=lambda: app.state.settings,
            blobs=GuardedBlobs(),  # type: ignore[arg-type]
        )
        assert calls == []
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            assert material.status == "ready"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Extraction)
                    .where(Extraction.material_id == material_id)
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(Chunk)) == 0
            assert (
                session.scalar(
                    text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                    {"id": hex_id(material_id)},
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(Extraction)) == 0


def test_code_ingest_bom_crlf_invalid_utf8_refusal_no_failed() -> None:
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        valid = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={
                "file": (
                    "bom.py",
                    b"\xef\xbb\xbfline_one\r\nline_two\r",
                    "text/x-python",
                )
            },
        )
        assert valid.status_code == 200, valid.text
        valid_id = valid.json()["material"]["id"]
        assert _wait_settled(client, valid_id) == "ready"
        valid_detail = client.get(f"/api/v1/materials/{valid_id}").json()
        assert valid_detail["extraction"]["extractor"] == "source"
        assert valid_detail["extraction"]["markdown"] == "line_one\r\nline_two\r"

        refused = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("bad.py", b"\xff\xfe\x00bad", "text/x-python")},
        )
        assert refused.status_code == 200, refused.text
        refused_id = refused.json()["material"]["id"]
        assert _wait_settled(client, refused_id) == "ready"
        refused_detail = client.get(f"/api/v1/materials/{refused_id}").json()
        assert refused_detail["material"]["status"] == "ready"
        assert refused_detail["extraction"] is None
        with app.state.session_factory() as session:
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Extraction)
                    .where(Extraction.material_id == refused_id)
                )
                == 0
            )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Chunk)
                    .join(Extraction, Chunk.extraction_id == Extraction.id)
                    .where(Extraction.material_id == refused_id)
                )
                == 0
            )
            assert (
                session.scalar(
                    text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                    {"id": hex_id(refused_id)},
                )
                == 0
            )


def test_source_revision_hooks_version_replacement_and_source_sync_gating(tmp_path: Path) -> None:
    folder = tmp_path / "linked"
    folder.mkdir()
    initial = b"print('v1')\n"
    (folder / "sample.py").write_bytes(initial)
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        with app.state.session_factory() as session:
            service = SourcesService(session, app.state.blobs, settings=app.state.settings)
            source = service.create_source(
                profile_id,
                label="Code",
                path=str(folder),
                course_id=course_id,
                include_globs=["*.py"],
            )
            report = service.scan(profile_id, source.id)
            assert report.stats["new"] == 1
            material = session.scalars(
                select(Material).where(Material.source_id == source.id)
            ).one()
            material_id = material.id
            old_sha = material.blob_sha
            assert old_sha == hashlib.sha256(initial).hexdigest()
            old_revisions = list(
                session.scalars(
                    select(SourceRevision).where(SourceRevision.material_id == material_id)
                )
            )
            assert [revision.revision_key for revision in old_revisions] == [old_sha]

            updated = b"print('v2')\n"
            target = folder / "sample.py"
            target.write_bytes(updated)
            future = time.time() + 10
            os.utime(target, (future, future))
            service.scan(profile_id, source.id)
            session.refresh(material)
            assert material.blob_sha == hashlib.sha256(updated).hexdigest()
            revisions = list(
                session.scalars(
                    select(SourceRevision)
                    .where(SourceRevision.material_id == material_id)
                    .order_by(SourceRevision.created_at)
                )
            )
            assert {revision.revision_key for revision in revisions} == {
                old_sha,
                hashlib.sha256(updated).hexdigest(),
            }
            assert all(revision.projection_status == "pending" for revision in revisions)
            session.commit()

            disabled_settings = app.state.settings.model_copy(update={"source_code_enabled": False})
            disabled_folder = tmp_path / "disabled"
            disabled_folder.mkdir()
            (disabled_folder / "nope.py").write_bytes(b"print('no')\n")
            disabled_service = SourcesService(session, app.state.blobs, settings=disabled_settings)
            disabled_source = disabled_service.create_source(
                profile_id,
                label="Disabled",
                path=str(disabled_folder),
                course_id=course_id,
                include_globs=["*.py"],
            )
            disabled_report = disabled_service.scan(profile_id, disabled_source.id)
            assert disabled_report.stats["new"] == 0
            assert disabled_report.stats["skipped"] == 1
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Material)
                    .where(Material.source_id == disabled_source.id)
                )
                == 0
            )
            with pytest.raises(SourceFeatureDisabled):
                disabled_service.ingest_file(profile_id, disabled_source.id, "nope.py")


def test_scan_scheduler_uses_app_settings_for_source_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    enabled_dir = tmp_path / "scheduler-enabled"
    enabled_dir.mkdir()
    (enabled_dir / "scheduled.py").write_bytes(b"print('scheduled')\n")
    with _source_client(source_code_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        created = client.post(
            "/api/v1/sources",
            json={
                "label": "Scheduled code",
                "path": str(enabled_dir),
                "course_id": course_id,
                "include_globs": ["*.py"],
            },
        )
        assert created.status_code == 201, created.text
        app.state.scans.scan_all(force=True)
        with app.state.session_factory() as session:
            material = session.scalars(
                select(Material).where(Material.filename == "scheduled.py")
            ).one()
            assert material.kind == "code"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(SourceRevision)
                    .where(SourceRevision.material_id == material.id)
                )
                == 1
            )

    disabled_dir = tmp_path / "scheduler-disabled"
    disabled_dir.mkdir()
    (disabled_dir / "blocked.py").write_bytes(b"print('blocked')\n")
    with _source_client(source_code_enabled=False) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        created = client.post(
            "/api/v1/sources",
            json={
                "label": "Blocked code",
                "path": str(disabled_dir),
                "course_id": course_id,
                "include_globs": ["*.py"],
            },
        )
        assert created.status_code == 201, created.text
        import app.services.source.detect as source_detect

        monkeypatch.setattr(
            source_detect,
            "get_settings",
            lambda: app.state.settings.model_copy(update={"source_code_enabled": True}),
        )
        app.state.scans.scan_all(force=True)
        with app.state.session_factory() as session:
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Material)
                    .where(Material.filename == "blocked.py")
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(SourceRevision)) == 0


def test_notebook_upload_cell_source_only_and_outputs_markers_absent_from_extraction_chunks_fts_chat_export_source_units_text_backup(
    tmp_path: Path,
) -> None:
    source_marker = "SYNTHETIC-CELL-SOURCE-MARKER"
    output_marker = "SYNTHETIC-OUTPUT-ATTACHMENT-METADATA-MARKER"
    id_marker = "PRESERVED-CELL-ID-MARKER-741"
    active_marker = "<script>alert('SYNTHETIC-ACTIVE-HTML')</script><svg onload=1>"
    remote_marker = "https://remote.invalid/synthetic.png"
    first_source = f"print('{source_marker}')\r\n"
    second_source = f"# heading {source_marker}\n"
    content = _notebook_bytes(
        [
            {
                "cell_type": "code",
                "id": id_marker,
                "source": [first_source],
                "outputs": [
                    {
                        "output_type": "stream",
                        "text": [output_marker, active_marker, remote_marker],
                    }
                ],
                "execution_count": 999,
                "metadata": {"marker": output_marker},
                "attachments": {"a.svg": output_marker},
            },
            {
                "cell_type": "markdown",
                "id": "cell-0001",
                "source": second_source,
                "attachments": {"b.png": output_marker},
            },
        ]
    )
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        uploaded = client.post(
            "/api/v1/materials",
            params={"course_id": course_id},
            files={"file": ("leak.ipynb", content, "application/json")},
        )
        assert uploaded.status_code == 200, uploaded.text
        body = uploaded.json()
        assert body["material"]["kind"] == "notebook"
        assert any(warning["code"] == "notebook_whole_file_upload" for warning in body["warnings"])
        material_id = body["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"
        forbidden_markers = (
            output_marker,
            id_marker,
            active_marker,
            remote_marker,
        )

        detail = client.get(f"/api/v1/materials/{material_id}")
        assert detail.status_code == 200, detail.text
        detail_body = detail.json()
        assert detail_body["material"]["status"] == "ready"
        extraction = detail_body["extraction"]
        assert extraction is not None
        assert extraction["extractor"] == "source"
        assert extraction["markdown"] == f"{first_source}\n\n{second_source}"
        assert source_marker in extraction["markdown"]
        extraction_text = json.dumps(detail_body, ensure_ascii=False)
        for marker in forbidden_markers:
            assert marker not in extraction_text

        with app.state.session_factory() as session:
            extraction_row = session.scalars(
                select(Extraction).where(Extraction.material_id == material_id)
            ).one()
            assert extraction_row.markdown == f"{first_source}\n\n{second_source}"
            chunk_rows = list(
                session.scalars(select(Chunk).where(Chunk.extraction_id == extraction_row.id))
            )
            assert chunk_rows
            chunk_text = "\n".join(chunk.text for chunk in chunk_rows)
            assert source_marker in chunk_text
            for marker in forbidden_markers:
                assert marker not in chunk_text
            for table in ("material_fts", "material_fts_trigram"):
                row = session.execute(
                    text(f"SELECT markdown, title FROM {table} WHERE material_id = :id"),
                    {"id": hex_id(material_id)},
                ).one()
                fts_text = f"{row[0]} {row[1]}"
                assert source_marker in fts_text
                for marker in forbidden_markers:
                    assert marker not in fts_text

        search_output = client.get(
            "/api/v1/search", params={"q": output_marker, "course_id": course_id}
        )
        assert search_output.status_code == 200, search_output.text
        assert search_output.json()["hits"] == []
        search_source = client.get(
            "/api/v1/search", params={"q": source_marker, "course_id": course_id}
        )
        assert search_source.status_code == 200, search_source.text
        assert any(str(hit["material_id"]) == material_id for hit in search_source.json()["hits"])

        summary = client.get(f"/api/v1/materials/{material_id}/source")
        assert summary.status_code == 200, summary.text
        summary_body = summary.json()
        assert summary_body["capabilities"]["outputs_hidden"] is True
        assert summary_body["capabilities"]["symbols"] is False
        assert [unit["unit_key"] for unit in summary_body["units"]] == [
            "cell-0000",
            "cell-0001",
        ]
        assert id_marker not in summary.text
        slice_response = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0000")
        assert slice_response.status_code == 200, slice_response.text
        assert slice_response.json()["text"] == first_source
        assert id_marker not in slice_response.text
        with app.state.session_factory() as session:
            units = list(
                session.scalars(
                    select(SourceUnit).where(SourceUnit.revision_id == summary_body["revision_id"])
                )
            )
            assert len(units) == 2
            unit_text = "\n".join(unit.text for unit in units)
            assert source_marker in unit_text
            for marker in forbidden_markers:
                assert marker not in unit_text
            assert all(unit.unit_key.startswith("cell-") for unit in units)

        chat_session = client.post("/api/v1/chat/sessions", json={"title": "Leak"})
        assert chat_session.status_code == 201, chat_session.text
        preview = client.post(
            "/api/v1/evidence/preview",
            json={
                "chat_session_id": chat_session.json()["id"],
                "mode": "fresh",
                "intent": "ask",
                "input": {
                    "kind": "source_selection",
                    "material_id": material_id,
                    "revision_id": summary_body["revision_id"],
                    "unit_key": "cell-0000",
                    "start_byte": 0,
                    "end_byte": len(first_source.encode()),
                },
                "retention": "excerpt",
                "question": "What does this cell do?",
            },
        )
        assert preview.status_code == 200, preview.text
        assert source_marker in preview.text
        for marker in forbidden_markers:
            assert marker not in preview.text

        exported = client.get(f"/api/v1/courses/{course_id}/export")
        assert exported.status_code == 200, exported.text
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            blob_members: list[bytes] = []
            for name in archive.namelist():
                member = archive.read(name)
                if name.startswith("blobs/"):
                    blob_members.append(member)
                    continue
                for marker in forbidden_markers:
                    assert marker.encode() not in member, (name, marker)
            assert any(output_marker.encode() in member for member in blob_members)

        backup = client.get("/api/v1/backup/export")
        assert backup.status_code == 200, backup.text
        with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
            database_bytes = archive.read("database.sqlite")
            for marker in forbidden_markers:
                assert marker.encode("utf-8") not in database_bytes, marker
            inspect_path = tmp_path / "leak-inspect.sqlite3"
            inspect_path.write_bytes(database_bytes)
            connection = sqlite3.connect(str(inspect_path))
            try:
                stored = connection.execute(
                    "SELECT text FROM source_units ORDER BY ordinal"
                ).fetchall()
                assert [row[0] for row in stored] == [first_source, second_source]
                blob_members = [
                    archive.read(name) for name in archive.namelist() if name.startswith("blobs/")
                ]
                assert any(output_marker.encode() in member for member in blob_members)
            finally:
                connection.close()


def test_notebook_ingest_malformed_refused_no_extraction_no_failed() -> None:
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        cases = [
            (b"{}", "malformed_notebook"),
            (b'{"nbformat":4,"nbformat":4,"cells":[]}', "duplicate_key"),
            (
                b'{"nbformat":4,"cells":[{"cell_type":"code","source":"a\\u0000b"}]}',
                "binary_or_undecodable",
            ),
            (
                b'{"nbformat":4,"cells":[{"cell_type":"code","source":"a\\u202eb"}]}',
                "unsafe_text",
            ),
        ]
        for index, (payload, expected) in enumerate(cases):
            uploaded = client.post(
                "/api/v1/materials",
                params={"course_id": course_id},
                files={"file": (f"bad-{index}.ipynb", payload, "application/json")},
            )
            assert uploaded.status_code == 200, uploaded.text
            material_id = uploaded.json()["material"]["id"]
            assert _wait_settled(client, material_id) == "ready"
            detail = client.get(f"/api/v1/materials/{material_id}").json()
            assert detail["material"]["status"] == "ready"
            assert detail["extraction"] is None
            with app.state.session_factory() as session:
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(Extraction)
                        .where(Extraction.material_id == material_id)
                    )
                    == 0
                )
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(Chunk)
                        .join(Extraction, Chunk.extraction_id == Extraction.id)
                        .where(Extraction.material_id == material_id)
                    )
                    == 0
                )
                assert (
                    session.scalar(
                        text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                        {"id": hex_id(material_id)},
                    )
                    == 0
                )
            summary = client.get(f"/api/v1/materials/{material_id}/source")
            assert summary.status_code == 200, summary.text
            assert summary.json()["projection_status"] == "refused"
            assert summary.json()["refusal_code"] == expected
            assert summary.json()["units"] == []
            assert summary.json()["truncated"] is False


def test_notebook_oversize_preload_check_before_blobs_get_no_extraction_chunks_fts() -> None:
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            kind="notebook",
            filename="huge.ipynb",
            data=b'{"nbformat":4,"cells":[]}',
            size_override=SOURCE_MAX_NOTEBOOK_FILE_BYTES + 1,
            status="pending",
        )
        calls: list[str] = []

        class GuardedBlobs:
            def get(self, sha256: str) -> bytes | None:
                calls.append(sha256)
                raise AssertionError("oversized notebook blob must never be loaded")

        _handler_result(
            app,
            material_id=material_id,
            settings_provider=lambda: app.state.settings,
            blobs=GuardedBlobs(),  # type: ignore[arg-type]
        )
        assert calls == []
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            assert material.status == "ready"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Extraction)
                    .where(Extraction.material_id == material_id)
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(Chunk)) == 0
            assert (
                session.scalar(
                    text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                    {"id": hex_id(material_id)},
                )
                == 0
            )


def test_notebook_ingest_flag_flip_leaves_pending_no_extraction() -> None:
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            kind="notebook",
            filename="flip.ipynb",
            data=_notebook_bytes([{"cell_type": "code", "source": "print('flip')\n"}]),
            status="pending",
        )
        state = {"enabled": False}

        def provider() -> Settings:
            return cast(
                Settings,
                app.state.settings.model_copy(update={"source_notebook_enabled": state["enabled"]}),
            )

        _handler_result(app, material_id=material_id, settings_provider=provider)
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            assert material.status == "pending"
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Extraction)
                    .where(Extraction.material_id == material_id)
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(Chunk)) == 0
            assert (
                session.scalar(
                    text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                    {"id": hex_id(material_id)},
                )
                == 0
            )
            assert session.scalar(select(func.count()).select_from(SourceUnit)) == 0

        state["enabled"] = True
        _handler_result(app, material_id=material_id, settings_provider=provider)
        with app.state.session_factory() as session:
            material = session.get(Material, material_id)
            assert material is not None
            assert material.status == "ready"
            extraction = session.scalars(
                select(Extraction).where(Extraction.material_id == material_id)
            ).one()
            assert extraction.extractor == "source"
            assert extraction.markdown == "print('flip')\n"


def test_notebook_source_sync_flag_gating_and_reingest_revision_hook(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "notebooks"
    folder.mkdir()
    content = _notebook_bytes([{"cell_type": "code", "source": "x = 1\n"}])
    (folder / "lesson.ipynb").write_bytes(content)
    with _source_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        with app.state.session_factory() as session:
            service = SourcesService(session, app.state.blobs, settings=app.state.settings)
            source = service.create_source(
                profile_id,
                label="Notebooks",
                path=str(folder),
                course_id=course_id,
            )
            report = service.scan(profile_id, source.id)
            assert report.stats["new"] == 1
            material = session.scalars(
                select(Material).where(Material.source_id == source.id)
            ).one()
            assert material.kind == "notebook"
            revision = session.scalars(
                select(SourceRevision).where(SourceRevision.material_id == material.id)
            ).one()
            assert revision.format_id == "notebook"
            material_id = material.id
            session.commit()

        reingested = client.post(f"/api/v1/materials/{material_id}/reingest")
        assert reingested.status_code == 200, reingested.text
        denied = client.post(f"/api/v1/materials/{material_id}/reingest", json={"mode": "ocr"})
        assert denied.status_code == 422
        assert denied.json()["detail"]["code"] == "extraction_mode_not_applicable"

        disabled_settings = app.state.settings.model_copy(update={"source_notebook_enabled": False})
        with app.state.session_factory() as session:
            disabled_service = SourcesService(session, app.state.blobs, settings=disabled_settings)
            assert disabled_service.scan(profile_id, source.id).stats["skipped"] == 1
            with pytest.raises(SourceFeatureDisabled):
                disabled_service.ingest_file(profile_id, source.id, "lesson.ipynb")


def test_notebook_ingest_busy_gate_timeout_defers_pending_no_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.source import service as source_service_module

    source_service_module.reset_projection_gate()
    try:
        with _source_client(source_notebook_enabled=True) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            content = _notebook_bytes([{"cell_type": "code", "source": "busy = 1\n"}])
            material_id = _seed_material(
                app,
                profile_id=profile_id,
                course_id=course_id,
                kind="notebook",
                filename="busy.ipynb",
                data=content,
                status="pending",
            )
            monkeypatch.setattr("app.pipelines.ingest.NOTEBOOK_INGEST_GATE_TIMEOUT_SECONDS", 0.05)
            assert source_service_module._PROJECTION_GATE.try_acquire(profile_id)
            try:
                _handler_result(
                    app,
                    material_id=material_id,
                    settings_provider=lambda: app.state.settings,
                )
            finally:
                source_service_module._PROJECTION_GATE.release(profile_id)
            with app.state.session_factory() as session:
                material = session.get(Material, material_id)
                assert material is not None
                assert material.status == "pending"
                assert material.status != "failed"
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(Extraction)
                        .where(Extraction.material_id == material_id)
                    )
                    == 0
                )
                assert session.scalar(select(func.count()).select_from(Chunk)) == 0
                assert (
                    session.scalar(
                        text("SELECT count(*) FROM material_fts WHERE material_id = :id"),
                        {"id": hex_id(material_id)},
                    )
                    == 0
                )
                assert session.scalar(select(func.count()).select_from(SourceUnit)) == 0

            _handler_result(
                app,
                material_id=material_id,
                settings_provider=lambda: app.state.settings,
            )
            with app.state.session_factory() as session:
                material = session.get(Material, material_id)
                assert material is not None and material.status == "ready"
                extraction = session.scalars(
                    select(Extraction).where(Extraction.material_id == material_id)
                ).one()
                assert extraction.extractor == "source"
                assert extraction.markdown == "busy = 1\n"
    finally:
        source_service_module.reset_projection_gate()


def test_notebook_ingest_shares_projection_gate_with_route_projections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.source import service as source_service_module
    from app.services.source.projectors.notebook import project_notebook as real_project

    source_service_module.reset_projection_gate()
    try:
        with _source_client(source_notebook_enabled=True) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            with app.state.session_factory() as session:
                user = User(email="second-source@example.test", password_hash=None)
                session.add(user)
                session.flush()
                second_profile = Profile(user_id=user.id, name="Second", is_default=True)
                session.add(second_profile)
                session.flush()
                second_course = Course(profile_id=second_profile.id, title="Second")
                session.add(second_course)
                session.commit()
                profile2_id = second_profile.id
                course2_id = second_course.id

            lock = threading.Lock()
            counters: dict[str, Any] = {
                "active": 0,
                "max_active": 0,
                "by_profile": {},
                "max_by_profile": {},
                "calls": [],
            }

            def slow_project(data: bytes, *, filename: str, cancel_event: Any = None) -> Any:
                profile = getattr(threading.current_thread(), "source_test_profile", None)
                with lock:
                    counters["active"] += 1
                    counters["max_active"] = max(counters["max_active"], counters["active"])
                    counters["by_profile"][profile] = counters["by_profile"].get(profile, 0) + 1
                    counters["max_by_profile"][profile] = max(
                        counters["max_by_profile"].get(profile, 0),
                        counters["by_profile"][profile],
                    )
                    counters["calls"].append(profile)
                try:
                    time.sleep(0.2)
                    return real_project(data, filename=filename)
                finally:
                    with lock:
                        counters["active"] -= 1
                        counters["by_profile"][profile] -= 1

            monkeypatch.setattr("app.pipelines.ingest.project_notebook", slow_project)

            def run_ingest(material_id: str, profile: str) -> None:
                threading.current_thread().source_test_profile = profile  # type: ignore[attr-defined]
                _handler_result(
                    app,
                    material_id=material_id,
                    settings_provider=lambda: app.state.settings,
                )

            # A route projection holds profile 1; ingest for profile 1 must wait
            # while ingest for profile 2 can use the second global slot.
            m1 = _seed_material(
                app,
                profile_id=profile_id,
                course_id=course_id,
                kind="notebook",
                filename="p1a.ipynb",
                data=_notebook_bytes([{"cell_type": "code", "source": "p1a\n"}]),
            )
            m2 = _seed_material(
                app,
                profile_id=profile2_id,
                course_id=course2_id,
                kind="notebook",
                filename="p2a.ipynb",
                data=_notebook_bytes([{"cell_type": "code", "source": "p2a\n"}]),
            )
            assert source_service_module._PROJECTION_GATE.try_acquire(profile_id)
            threads = [
                threading.Thread(target=run_ingest, args=(m1, profile_id)),
                threading.Thread(target=run_ingest, args=(m2, profile2_id)),
            ]
            threads[0].start()
            threads[1].start()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and profile2_id not in counters["calls"]:
                time.sleep(0.01)
            assert counters["calls"] == [profile2_id]
            threads[1].join(timeout=10)
            assert not threads[1].is_alive()
            assert profile_id not in counters["calls"]
            source_service_module._PROJECTION_GATE.release(profile_id)
            threads[0].join(timeout=10)
            assert not threads[0].is_alive()
            assert set(counters["calls"]) == {profile_id, profile2_id}
            assert counters["max_by_profile"][profile_id] == 1
            assert counters["max_by_profile"][profile2_id] == 1
            with app.state.session_factory() as session:
                for material_id in (m1, m2):
                    material = session.get(Material, material_id)
                    assert material is not None and material.status == "ready"

            counters.update(
                {
                    "active": 0,
                    "max_active": 0,
                    "by_profile": {},
                    "max_by_profile": {},
                    "calls": [],
                }
            )
            materials: list[tuple[str, str]] = []
            for index in range(4):
                profile = profile_id if index % 2 == 0 else profile2_id
                course = course_id if profile == profile_id else course2_id
                material_id = _seed_material(
                    app,
                    profile_id=profile,
                    course_id=course,
                    kind="notebook",
                    filename=f"bound-{index}.ipynb",
                    data=_notebook_bytes([{"cell_type": "code", "source": f"bound {index}\n"}]),
                )
                materials.append((material_id, profile))
            threads = [
                threading.Thread(target=run_ingest, args=(material_id, profile))
                for material_id, profile in materials
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)
                assert not thread.is_alive()
            assert counters["max_active"] <= 2
            assert all(value <= 1 for value in counters["max_by_profile"].values())
            assert len(counters["calls"]) == 4
            with app.state.session_factory() as session:
                for material_id, _profile in materials:
                    material = session.get(Material, material_id)
                    assert material is not None and material.status == "ready"
                    assert (
                        session.scalar(
                            select(func.count())
                            .select_from(Extraction)
                            .where(Extraction.material_id == material_id)
                        )
                        == 1
                    )
    finally:
        source_service_module.reset_projection_gate()
