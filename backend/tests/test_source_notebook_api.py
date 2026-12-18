from __future__ import annotations

import json
import logging
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.core.config import Settings
from app.domain.models import Blob, Job, Material, SourceRevision, SourceUnit
from app.main import create_app
from app.services.source import service as source_service_module
from app.services.source.limits import SOURCE_UNIT_SLICE_MAX_BYTES
from app.services.source.service import reset_projection_gate

SOURCE_MARKER = "SYNTHETIC-NOTEBOOK-SOURCE-MARKER"
OUTPUT_MARKER = "SYNTHETIC-NOTEBOOK-OUTPUT-MARKER"
ID_MARKER = "CELL-ID-PRESERVED-MARKER-123"


@contextmanager
def _notebook_client(**flags: Any) -> Iterator[TestClient]:
    tmp = Path(tempfile.mkdtemp(prefix="sa-notebook-api-"))
    settings = Settings(data_dir=tmp, log_level="WARNING", **flags)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _course(client: TestClient) -> str:
    response = client.post("/api/v1/courses", json={"title": "Notebooks"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _notebook_payload() -> bytes:
    document = {
        "nbformat": 4,
        "cells": [
            {
                "cell_type": "code",
                "id": ID_MARKER,
                "source": ["print('", SOURCE_MARKER, "')\r\n", "value = '😀'\r\n"],
                "outputs": [{"output_type": "stream", "text": [OUTPUT_MARKER]}],
                "execution_count": 77,
                "metadata": {"marker": OUTPUT_MARKER},
                "attachments": {"a.svg": "<svg>"},
            },
            {
                "cell_type": "markdown",
                "id": "cell-0001",
                "source": "",
                "attachments": {"b.png": OUTPUT_MARKER},
            },
            {"cell_type": "raw", "source": "line1\nline2\n"},
        ],
    }
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _upload_notebook(client: TestClient, course_id: str, data: bytes | None = None) -> Any:
    return client.post(
        "/api/v1/materials",
        params={"course_id": course_id},
        files={"file": ("lesson.ipynb", data or _notebook_payload(), "application/json")},
    )


def _wait_settled(client: TestClient, material_id: str) -> str:
    import time

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/materials/{material_id}")
        if detail.status_code == 200 and detail.json()["material"]["status"] in (
            "ready",
            "failed",
        ):
            return str(detail.json()["material"]["status"])
        time.sleep(0.05)
    raise AssertionError("material never settled")


def _seed_notebook(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    data: bytes | None = None,
) -> str:
    payload = data or _notebook_payload()
    with app.state.session_factory() as session:
        blob = app.state.blobs.put(payload, session=session)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="notebook",
            title="Seeded",
            filename="seeded.ipynb",
            blob_sha=blob.sha256,
            status="ready",
        )
        session.add(material)
        session.commit()
        return str(material.id)


def test_source_notebook_summary_capabilities_units_slice_goldens() -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        course_id = _course(client)
        uploaded = _upload_notebook(client, course_id)
        assert uploaded.status_code == 200, uploaded.text
        body = uploaded.json()
        assert body["material"]["kind"] == "notebook"
        assert any(warning["code"] == "notebook_whole_file_upload" for warning in body["warnings"])
        material_id = body["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"

        summary_response = client.get(f"/api/v1/materials/{material_id}/source")
        assert summary_response.status_code == 200, summary_response.text
        assert summary_response.headers.get("cache-control") == "no-store"
        assert summary_response.headers.get("pragma") == "no-cache"
        summary = summary_response.json()
        assert summary["format_id"] == "notebook"
        assert summary["projection_status"] == "ready"
        assert summary["refusal_code"] is None
        assert summary["truncated"] is False
        assert summary["capabilities"] == {
            "read_only": True,
            "selection": True,
            "outputs_hidden": True,
            "symbols": False,
        }
        assert [unit["unit_key"] for unit in summary["units"]] == [
            "cell-0000",
            "cell-0001",
            "cell-0002",
        ]
        assert [unit["ordinal"] for unit in summary["units"]] == [0, 1, 2]
        assert [unit["kind"] for unit in summary["units"]] == [
            "notebook_code",
            "notebook_markdown",
            "notebook_raw",
        ]
        assert summary["units"][0]["bytes"] == len(
            f"print('{SOURCE_MARKER}')\r\nvalue = '😀'\r\n".encode()
        )
        assert summary["units"][1]["bytes"] == 0
        assert summary["units"][1]["line_count"] == 1
        assert summary["units"][2]["bytes"] == len(b"line1\nline2\n")

        full = client.get(
            f"/api/v1/materials/{material_id}/source/units/cell-0000",
            params={"start": 0, "count": 10_000},
        )
        assert full.status_code == 200, full.text
        piece = full.json()
        assert piece["text"] == f"print('{SOURCE_MARKER}')\r\nvalue = '😀'\r\n"
        assert piece["eof"] is True
        assert piece["start_byte"] == 0
        assert piece["end_byte"] == summary["units"][0]["bytes"]
        assert piece["unit_byte_length"] == summary["units"][0]["bytes"]
        locator = piece["locator"]
        assert locator["coordinate_space"] == "source"
        assert locator["format_id"] == "notebook"
        assert locator["unit_key"] == "cell-0000"
        assert locator["unit_kind"] == "notebook_code"
        assert locator["revision_id"] == summary["revision_id"]
        assert locator["revision_key"] == summary["revision_key"]
        assert locator["line_start"] == 1
        assert locator["column_start"] == 0
        assert len(locator["source_digest"]) == 64
        assert OUTPUT_MARKER not in full.text
        assert ID_MARKER not in full.text

        first_line_bytes = len(f"print('{SOURCE_MARKER}')".encode())
        partial = client.get(
            f"/api/v1/materials/{material_id}/source/units/cell-0000",
            params={"start": 0, "count": first_line_bytes},
        ).json()
        assert partial["text"] == f"print('{SOURCE_MARKER}')"
        assert partial["locator"]["line_start"] == 1
        assert partial["locator"]["line_end"] == 2
        assert partial["locator"]["source_digest"] == locator["source_digest"]

        crlf_split = client.get(
            f"/api/v1/materials/{material_id}/source/units/cell-0000",
            params={"start": first_line_bytes + 1, "count": 2},
        )
        assert crlf_split.status_code == 422
        assert crlf_split.json()["detail"]["code"] == "invalid_source_range"

        empty_eof = client.get(
            f"/api/v1/materials/{material_id}/source/units/cell-0001",
            params={"start": 0, "count": 10},
        )
        assert empty_eof.status_code == 200, empty_eof.text
        empty = empty_eof.json()
        assert empty["text"] == ""
        assert empty["eof"] is True
        assert empty["start_byte"] == 0 and empty["end_byte"] == 0
        assert empty["unit_byte_length"] == 0
        assert empty["locator"] is None

        for params in (
            {"start": 0, "count": 0},
            {"start": 0, "count": SOURCE_UNIT_SLICE_MAX_BYTES + 1},
            {"start": summary["units"][0]["bytes"] + 1},
        ):
            invalid = client.get(
                f"/api/v1/materials/{material_id}/source/units/cell-0000",
                params=params,
            )
            assert invalid.status_code == 422
            assert invalid.json()["detail"]["code"] == "invalid_source_range"

        missing_unit = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0400")
        assert missing_unit.status_code == 404
        assert missing_unit.json()["detail"]["code"] == "source_not_found"

        reingest = client.post(f"/api/v1/materials/{material_id}/reingest", json={"mode": "text"})
        assert reingest.status_code == 200, reingest.text
        assert _wait_settled(client, material_id) == "ready"
        denied = client.post(f"/api/v1/materials/{material_id}/reingest", json={"mode": "ocr"})
        assert denied.status_code == 422
        assert denied.json()["detail"]["code"] == "extraction_mode_not_applicable"


def test_notebook_upload_warning_only_on_enabled_acceptance_and_suffix_listing() -> None:
    with _notebook_client() as client:
        course_id = _course(client)
        accepted = client.get("/api/v1/materials/accepted").json()
        assert ".ipynb" not in accepted["suffixes"]
        refused = _upload_notebook(client, course_id)
        assert refused.status_code == 503
        assert refused.json()["detail"]["code"] == "feature_disabled"
        assert refused.json()["detail"].get("reason") != "unsupported_type"
        assert "lesson.ipynb" not in refused.text
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        with app.state.session_factory() as session:
            blob_count = session.scalar(select(func.count()).select_from(Blob))
            assert blob_count == 0
            assert session.scalar(select(func.count()).select_from(Material)) == 0
            assert session.scalar(select(func.count()).select_from(SourceRevision)) == 0
        seeded = _seed_notebook(app, profile_id=profile_id, course_id=course_id)
        reingest = client.post(f"/api/v1/materials/{seeded}/reingest")
        assert reingest.status_code == 503
        assert reingest.json()["detail"]["code"] == "feature_disabled"
        with app.state.session_factory() as session:
            assert list(session.scalars(select(Job).where(Job.type == "ingest"))) == []

    with _notebook_client(source_notebook_enabled=True) as client:
        course_id = _course(client)
        accepted = client.get("/api/v1/materials/accepted").json()
        assert ".ipynb" in accepted["suffixes"]
        uploaded = _upload_notebook(client, course_id)
        assert uploaded.status_code == 200, uploaded.text
        warnings = uploaded.json()["warnings"]
        assert [warning["code"] for warning in warnings] == ["notebook_whole_file_upload"]
        material_id = uploaded.json()["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"


def test_source_notebook_refused_summary_typed_and_slice_conflict() -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        for payload, code in (
            (b"{}", "malformed_notebook"),
            (b'{"nbformat":4,"nbformat":4,"cells":[]}', "duplicate_key"),
        ):
            material_id = _seed_notebook(
                app, profile_id=profile_id, course_id=course_id, data=payload
            )
            summary = client.get(f"/api/v1/materials/{material_id}/source")
            assert summary.status_code == 200, summary.text
            body = summary.json()
            assert body["projection_status"] == "refused"
            assert body["refusal_code"] == code
            assert body["truncated"] is False
            assert body["units"] == []
            assert body["capabilities"]["outputs_hidden"] is True
            assert body["capabilities"]["symbols"] is False
            slice_response = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0000")
            assert slice_response.status_code == 409, slice_response.text
            assert slice_response.json()["detail"]["code"] == "source_refused"
            with app.state.session_factory() as session:
                assert session.scalar(select(func.count()).select_from(SourceUnit)) == 0


def test_source_notebook_missing_tampered_units_lazy_reproject_identical_slice_locator() -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        uploaded = _upload_notebook(client, course_id)
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"
        summary = client.get(f"/api/v1/materials/{material_id}/source").json()
        revision_id = summary["revision_id"]
        first = client.get(
            f"/api/v1/materials/{material_id}/source/units/cell-0000",
            params={"start": 0, "count": 12},
        ).json()
        with app.state.session_factory() as session:
            stored = list(
                session.scalars(
                    select(SourceUnit)
                    .where(SourceUnit.revision_id == revision_id)
                    .order_by(SourceUnit.ordinal)
                )
            )
            original = [(unit.unit_key, unit.text, unit.source_digest) for unit in stored]
            assert len(original) == 3

        def _assert_restored() -> None:
            summary_after = client.get(f"/api/v1/materials/{material_id}/source")
            assert summary_after.status_code == 200, summary_after.text
            assert [unit["unit_key"] for unit in summary_after.json()["units"]] == [
                "cell-0000",
                "cell-0001",
                "cell-0002",
            ]
            assert (
                client.get(
                    f"/api/v1/materials/{material_id}/source/units/cell-0000",
                    params={"start": 0, "count": 12},
                ).json()
                == first
            )
            with app.state.session_factory() as session:
                stored = list(
                    session.scalars(
                        select(SourceUnit)
                        .where(SourceUnit.revision_id == revision_id)
                        .order_by(SourceUnit.ordinal)
                    )
                )
                assert [
                    (unit.unit_key, unit.text, unit.source_digest) for unit in stored
                ] == original

        for ordinal in (0, 1, 2):
            with app.state.session_factory() as session:
                session.execute(
                    delete(SourceUnit).where(
                        SourceUnit.revision_id == revision_id,
                        SourceUnit.ordinal == ordinal,
                    )
                )
                session.commit()
            if ordinal == 2:
                # Drop the in-memory expected-count cache; persisted manifest
                # metadata on the retained units must still detect a trailing
                # deletion.
                source_service_module.reset_projection_gate()
            _assert_restored()

        with app.state.session_factory() as session:
            session.execute(delete(SourceUnit).where(SourceUnit.revision_id == revision_id))
            session.commit()
        _assert_restored()

        with app.state.session_factory() as session:
            unit = session.scalars(
                select(SourceUnit).where(
                    SourceUnit.revision_id == revision_id, SourceUnit.ordinal == 0
                )
            ).one()
            unit.text = "TAMPERED-" + unit.text
            session.commit()
        _assert_restored()


def test_zero_cell_notebook_valid_single_projection_no_respawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_notebook(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=json.dumps({"nbformat": 4, "cells": []}).encode(),
        )
        original_popen = subprocess.Popen
        spawns: list[int] = []

        def recording_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
            spawns.append(1)
            return original_popen(*args, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", recording_popen)
        first = client.get(f"/api/v1/materials/{material_id}/source")
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["format_id"] == "notebook"
        assert first_body["projection_status"] == "ready"
        assert first_body["refusal_code"] is None
        assert first_body["units"] == []
        assert first_body["capabilities"]["outputs_hidden"] is True
        assert first_body["capabilities"]["symbols"] is False
        second = client.get(f"/api/v1/materials/{material_id}/source")
        assert second.status_code == 200, second.text
        assert second.json() == first_body
        assert len(spawns) == 1
        # Cache reset/restart costs one bounded confirmation projection, then
        # the zero-cell notebook remains stable without re-spawning.
        source_service_module.reset_projection_gate()
        third = client.get(f"/api/v1/materials/{material_id}/source")
        assert third.status_code == 200, third.text
        assert third.json() == first_body
        assert len(spawns) == 2
        fourth = client.get(f"/api/v1/materials/{material_id}/source")
        assert fourth.status_code == 200, fourth.text
        assert fourth.json() == first_body
        assert len(spawns) == 2
        with app.state.session_factory() as session:
            assert session.scalars(select(SourceUnit)).all() == []


def test_notebook_out_of_range_unit_404_without_spawn_and_in_range_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_notebook(app, profile_id=profile_id, course_id=course_id)
        original_popen = subprocess.Popen
        spawns: list[int] = []

        def recording_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
            spawns.append(1)
            return original_popen(*args, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", recording_popen)
        summary = client.get(f"/api/v1/materials/{material_id}/source")
        assert summary.status_code == 200, summary.text
        summary_body = summary.json()
        revision_id = summary_body["revision_id"]
        assert len(spawns) == 1

        def _stored_units() -> list[tuple[int, str, str, str, Any]]:
            with app.state.session_factory() as session:
                rows = list(
                    session.scalars(
                        select(SourceUnit)
                        .where(SourceUnit.revision_id == revision_id)
                        .order_by(SourceUnit.ordinal)
                    )
                )
                return [
                    (
                        row.ordinal,
                        row.unit_key,
                        row.text,
                        row.source_digest,
                        row.enrichment,
                    )
                    for row in rows
                ]

        before = _stored_units()
        for unit_key in ("cell-0400", "cell-0499", "cell-0400", "cell-0499"):
            missing = client.get(f"/api/v1/materials/{material_id}/source/units/{unit_key}")
            assert missing.status_code == 404
            assert missing.json()["detail"]["code"] == "source_not_found"
        assert len(spawns) == 1
        assert _stored_units() == before

        with app.state.session_factory() as session:
            session.execute(
                delete(SourceUnit).where(
                    SourceUnit.revision_id == revision_id, SourceUnit.ordinal == 2
                )
            )
            for unit in session.scalars(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            ):
                unit.enrichment = None
            session.commit()
        source_service_module.reset_projection_gate()
        legacy_summary = client.get(f"/api/v1/materials/{material_id}/source")
        assert legacy_summary.status_code == 200, legacy_summary.text
        assert [unit["unit_key"] for unit in legacy_summary.json()["units"]] == [
            "cell-0000",
            "cell-0001",
        ]
        repaired = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0002")
        assert repaired.status_code == 200, repaired.text
        assert repaired.json()["text"] == "line1\nline2\n"
        assert len(spawns) == 2
        restored = _stored_units()
        assert [row[0] for row in restored] == [0, 1, 2]
        assert all(row[4] == {"cell_count": 3} for row in restored)
        after_repair_spawns = len(spawns)
        again = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0499")
        assert again.status_code == 404
        assert len(spawns) == after_repair_spawns
        assert _stored_units() == restored


def test_selection_missing_notebook_unit_forces_lazy_reprojection() -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        uploaded = _upload_notebook(client, course_id)
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"
        summary = client.get(f"/api/v1/materials/{material_id}/source").json()
        revision_id = summary["revision_id"]
        with app.state.session_factory() as session:
            session.execute(
                delete(SourceUnit).where(
                    SourceUnit.revision_id == revision_id, SourceUnit.ordinal == 2
                )
            )
            for unit in session.scalars(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            ):
                unit.enrichment = None
            session.commit()
        source_service_module.reset_projection_gate()
        selected = client.post(
            "/api/v1/evidence",
            json={
                "source_selection": {
                    "kind": "source_selection",
                    "material_id": material_id,
                    "revision_id": revision_id,
                    "unit_key": "cell-0002",
                    "start_byte": 0,
                    "end_byte": 5,
                }
            },
        )
        assert selected.status_code == 201, selected.text
        body = selected.json()
        assert body["quote"] == "line1"
        assert body["locator"]["unit_key"] == "cell-0002"
        with app.state.session_factory() as session:
            units = list(
                session.scalars(
                    select(SourceUnit)
                    .where(SourceUnit.revision_id == revision_id)
                    .order_by(SourceUnit.ordinal)
                )
            )
            assert [unit.unit_key for unit in units] == [
                "cell-0000",
                "cell-0001",
                "cell-0002",
            ]


def test_source_notebook_concurrent_get_semaphore_busy_no_partial_units() -> None:
    reset_projection_gate()
    try:
        with _notebook_client(source_notebook_enabled=True) as client:
            app = client.app
            assert isinstance(app, FastAPI)
            profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
            course_id = _course(client)
            material_id = _seed_notebook(app, profile_id=profile_id, course_id=course_id)
            assert source_service_module._PROJECTION_GATE.try_acquire(profile_id)
            try:
                busy = client.get(f"/api/v1/materials/{material_id}/source")
            finally:
                source_service_module._PROJECTION_GATE.release(profile_id)
            assert busy.status_code == 503, busy.text
            assert busy.json()["detail"]["code"] == "projection_busy"
            assert busy.headers.get("cache-control") == "no-store"
            with app.state.session_factory() as session:
                assert session.scalars(select(SourceUnit)).all() == []
            ready = client.get(f"/api/v1/materials/{material_id}/source")
            assert ready.status_code == 200, ready.text
            assert ready.json()["projection_status"] == "ready"
            with app.state.session_factory() as session:
                assert len(session.scalars(select(SourceUnit)).all()) == 3
    finally:
        reset_projection_gate()


def test_cell_id_marker_never_in_url_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    with _notebook_client(source_notebook_enabled=True) as client:
        app = client.app
        assert isinstance(app, FastAPI)
        course_id = _course(client)
        caplog.set_level(logging.DEBUG)
        uploaded = _upload_notebook(client, course_id)
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["material"]["id"]
        assert _wait_settled(client, material_id) == "ready"
        summary = client.get(f"/api/v1/materials/{material_id}/source")
        assert summary.status_code == 200
        assert ID_MARKER not in summary.text
        assert ID_MARKER not in uploaded.text
        units = summary.json()["units"]
        assert [unit["unit_key"] for unit in units] == [
            "cell-0000",
            "cell-0001",
            "cell-0002",
        ]
        slice_response = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0000")
        assert slice_response.status_code == 200
        assert ID_MARKER not in slice_response.text
        assert ID_MARKER not in caplog.text
        detail = client.get(f"/api/v1/materials/{material_id}")
        assert detail.status_code == 200
        assert ID_MARKER not in detail.text
        with app.state.session_factory() as session:
            unit = session.scalars(select(SourceUnit).limit(1)).one()
            assert ID_MARKER not in unit.text


def test_notebook_unit_key_hidden_404_before_feature_flag() -> None:
    with _notebook_client() as client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = _course(client)
        material_id = _seed_notebook(app, profile_id=profile_id, course_id=course_id)
        summary = client.get(f"/api/v1/materials/{material_id}/source")
        assert summary.status_code == 503
        assert summary.json()["detail"]["code"] == "feature_disabled"
        malformed_unit = client.get(f"/api/v1/materials/{material_id}/source/units/not-a-cell-key")
        assert malformed_unit.status_code == 404
        assert malformed_unit.json()["detail"]["code"] == "source_not_found"
        assert malformed_unit.headers.get("cache-control") == "no-store"
        valid_unit = client.get(f"/api/v1/materials/{material_id}/source/units/cell-0000")
        assert valid_unit.status_code == 503
        assert valid_unit.json()["detail"]["code"] == "feature_disabled"
        malformed_material = client.get("/api/v1/materials/not-a-uuid/source")
        assert malformed_material.status_code == 404
        assert malformed_material.json()["detail"]["code"] == "material_not_found"
