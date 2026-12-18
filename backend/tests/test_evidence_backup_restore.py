"""SQLite backup/restore coverage for operation-ledger expiry and MAC versions.

Backups are full SQLite snapshots: restored rows keep their original expiry and
MAC key version references. Restore never triggers an immediate ledger purge and
never rewrites MAC versions; expired rows replay before the next sweep and are
pruned from the active store by that sweep. Backups/exports remain independent
copies outside the active-store retention claim (plan 116 §4.1/§4.2).
"""

from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from conftest import mint_session
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import config as app_config
from app.core import secrets as secret_store
from app.core.config import Settings
from app.domain.models import OperationLedger, StudyEvidence
from app.services.platform import evidence as evidence_service
from app.services.platform.evidence import verify_quote_text


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _app(client: TestClient) -> Any:
    return cast(Any, client.app)


def _quiesce_background(client: TestClient) -> None:
    """Stop periodic DB workers before snapshotting/swapping the live SQLite file."""
    app = _app(client)
    for name in ("scans", "external_scans", "backups", "jobs"):
        scheduler = getattr(app.state, name, None)
        stop = getattr(scheduler, "stop", None)
        if callable(stop):
            stop()


def _export_backup(client: TestClient) -> bytes:
    _quiesce_background(client)
    response = client.get("/api/v1/backup/export")
    assert response.status_code == 200, response.text
    assert response.content
    return response.content


def _restore_backup(client: TestClient, package: bytes) -> None:
    response = client.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", package, "application/zip")},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "restored"
    # Restore revokes restored auth sessions and bumps token versions; the
    # test client re-authenticates as the same restored user for follow-up
    # feature assertions.
    app = _app(client)
    cookie, csrf, profile = mint_session(app, "session@study.local")
    client.headers["Cookie"] = cookie
    client.headers["X-CSRF-Token"] = csrf
    client.headers["X-Profile-Id"] = profile
    cast(Any, client).session_cookie = cookie


def _rotate_mac_config(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    *,
    active: str,
    previous: str,
) -> Settings:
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
    return rotated


def test_operation_ledger_backup_restore_expiry_semantics(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _quiesce_background(client)
    payload = {
        "text": "Backup expiry proof",
        "label": "Backup expiry",
        "client_operation_id": "backup-expiry-op",
    }
    created = client.post("/api/v1/evidence", json=payload)
    assert created.status_code == 201, created.text
    original_id = created.json()["id"]
    expired_at = datetime.now(UTC) - timedelta(days=1)
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "backup-expiry-op")
        )
        assert ledger is not None
        ledger.expires_at = expired_at
        db.commit()
    package = _export_backup(client)
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "backup-expiry-op")
        )
        assert ledger is not None
        db.delete(ledger)
        row = db.get(StudyEvidence, original_id)
        assert row is not None
        db.delete(row)
        db.commit()
    _restore_backup(client, package)
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "backup-expiry-op")
        )
        assert ledger is not None
        assert ledger.result_id == original_id
        assert ledger.expires_at is not None
        assert db.get(StudyEvidence, original_id) is not None
    replay_before_sweep = client.post("/api/v1/evidence", json=payload)
    assert replay_before_sweep.status_code == 201, replay_before_sweep.text
    assert replay_before_sweep.json()["id"] == original_id

    assert evidence_service.run_operation_ledger_purge(_factory(client)) == 1
    with _factory(client)() as db:
        assert (
            db.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "backup-expiry-op"
                )
            )
            is None
        )
    replay_after_sweep = client.post("/api/v1/evidence", json=payload)
    assert replay_after_sweep.status_code == 201, replay_after_sweep.text
    assert replay_after_sweep.json()["id"] != original_id


def test_operation_ledger_restore_prunes_expired_rows_next_sweep(
    client: TestClient,
) -> None:
    _quiesce_background(client)
    payload = {
        "text": "Restore prune proof",
        "client_operation_id": "restore-prune-op",
    }
    created = client.post("/api/v1/evidence", json=payload)
    assert created.status_code == 201, created.text
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "restore-prune-op")
        )
        assert ledger is not None
        ledger.expires_at = datetime.now(UTC) - timedelta(days=2)
        db.commit()
    package = _export_backup(client)
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "restore-prune-op")
        )
        assert ledger is not None
        db.delete(ledger)
        db.commit()
    _restore_backup(client, package)
    with _factory(client)() as db:
        assert (
            db.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "restore-prune-op"
                )
            )
            is not None
        )
    assert _app(client).state.scans.scan_all(force=True) == {}
    with _factory(client)() as db:
        assert (
            db.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "restore-prune-op"
                )
            )
            is None
        )


def test_mac_ring_previous_version_replay_after_backup_restore(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _quiesce_background(client)
    original_request_v1 = secret_store.get_secret("evidence:request-mac:v1")
    try:
        payload = {
            "text": "Backup MAC replay proof",
            "label": "Backup MAC replay",
            "client_operation_id": "backup-mac-replay-op",
        }
        created = client.post("/api/v1/evidence", json=payload)
        assert created.status_code == 201, created.text
        original_id = created.json()["id"]
        with _factory(client)() as db:
            row = db.get(StudyEvidence, original_id)
            assert row is not None
            quote = row.quote or ""
            quote_mac = row.quote_mac or ""
            assert row.mac_key_version == "v1"
        package = _export_backup(client)
        with _factory(client)() as db:
            ledger = db.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "backup-mac-replay-op"
                )
            )
            assert ledger is not None
            db.delete(ledger)
            row = db.get(StudyEvidence, original_id)
            assert row is not None
            db.delete(row)
            db.commit()
        _restore_backup(client, package)
        with _factory(client)() as db:
            restored_ledger = db.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "backup-mac-replay-op"
                )
            )
            assert restored_ledger is not None
            assert restored_ledger.result_id == original_id
            assert restored_ledger.request_mac_version == "v1"
            assert db.get(StudyEvidence, original_id) is not None
        _rotate_mac_config(monkeypatch, client, active="v2", previous="v1")
        replay = client.post("/api/v1/evidence", json=payload)
        assert replay.status_code == 201, replay.text
        assert replay.json()["id"] == original_id
        with _factory(client)() as db:
            row = db.get(StudyEvidence, original_id)
            assert row is not None
            assert row.mac_key_version == "v1"
            assert row.quote_mac == quote_mac
            assert verify_quote_text(quote, row.quote_mac or "", "v1") is True
        assert secret_store.get_secret("evidence:request-mac:v2") is None
    finally:
        if original_request_v1 is None:
            with suppress(Exception):
                secret_store.delete_secret("evidence:request-mac:v1")
        else:
            secret_store.set_secret("evidence:request-mac:v1", original_request_v1)


def _source_backup_client(tmp_path: Any) -> TestClient:
    from app.main import create_app

    app = create_app(
        Settings(
            data_dir=tmp_path,
            log_level="WARNING",
            app_env="test",
            source_code_enabled=True,
            source_notebook_enabled=True,
        )
    )
    return TestClient(app)


def _seed_source_backup_material(
    app: Any,
    *,
    profile_id: str,
    course_id: str,
    data: bytes = b"alpha = 1\nbeta = 2\n",
) -> tuple[str, str]:
    import hashlib

    from app.domain.models import Material
    from app.services.source.revisions import record_material_revision

    with app.state.session_factory() as db:
        blob = app.state.blobs.put(data, session=db)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="code",
            title="Backup source",
            filename="backup.py",
            blob_sha=blob.sha256,
            content_hash=hashlib.sha256(data).hexdigest(),
            status="ready",
        )
        db.add(material)
        db.flush()
        revision = record_material_revision(db, material=material, blob_sha=blob.sha256)
        assert revision is not None
        db.commit()
        return material.id, revision.id


def _create_source_backup_pins(
    client: TestClient,
    *,
    material_id: str,
    revision_id: str,
) -> tuple[str, str]:
    evidence_response = client.post(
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
    assert evidence_response.status_code == 201, evidence_response.text
    anchor_response = client.post(
        f"/api/v1/materials/{material_id}/anchors",
        json={
            "anchor_kind": "code_range",
            "revision_id": revision_id,
            "unit_key": "code",
            "start_byte": 0,
            "end_byte": 9,
        },
    )
    assert anchor_response.status_code == 201, anchor_response.text
    return str(evidence_response.json()["id"]), str(anchor_response.json()["id"])


def _inspect_backup_database(package: bytes, tmp_path: Any) -> tuple[bytes, Any]:
    import io
    import sqlite3
    import zipfile

    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        database = archive.read("database.sqlite")
    inspect_path = tmp_path / "backup-inspect.sqlite3"
    inspect_path.write_bytes(database)
    connection = sqlite3.connect(str(inspect_path))
    return database, connection


def test_source_backup_restore_includes_units_anchors_and_lazy_reprojection(
    tmp_path: Any,
) -> None:
    from sqlalchemy import delete, select

    from app.domain.models import DocumentAnchor, SourceRevision, SourceUnit

    client = _source_backup_client(tmp_path)
    with client:
        app = _app(client)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = str(client.post("/api/v1/courses", json={"title": "Backup"}).json()["id"])
        material_id, revision_id = _seed_source_backup_material(
            app, profile_id=profile_id, course_id=course_id
        )
        evidence_id, anchor_id = _create_source_backup_pins(
            client, material_id=material_id, revision_id=revision_id
        )
        with _factory(client)() as db:
            evidence = db.get(StudyEvidence, evidence_id)
            anchor = db.get(DocumentAnchor, anchor_id)
            assert evidence is not None and evidence.quote_mac is not None
            assert anchor is not None and anchor.quote_mac is not None
            expected_evidence = {
                "quote": evidence.quote,
                "locator": evidence.locator,
                "quote_mac": evidence.quote_mac,
                "mac_key_version": evidence.mac_key_version,
            }
            expected_anchor = {
                "quote": anchor.quote,
                "quote_mac": anchor.quote_mac,
                "mac_key_version": anchor.mac_key_version,
                "payload": anchor.payload,
            }
        package = _export_backup(client)
        _database, connection = _inspect_backup_database(package, tmp_path)
        try:
            assert connection.execute("SELECT COUNT(*) FROM source_revisions").fetchone()[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM source_units").fetchone()[0] == 1
            assert connection.execute("SELECT COUNT(*) FROM document_anchors").fetchone()[0] == 1
            unit_text = connection.execute("SELECT text FROM source_units").fetchone()[0]
            assert unit_text == "alpha = 1\nbeta = 2\n"
            anchor_mac = connection.execute(
                "SELECT quote_mac, mac_key_version FROM document_anchors"
            ).fetchone()
            assert anchor_mac == (expected_anchor["quote_mac"], "v1")
            evidence_mac = connection.execute(
                "SELECT quote_mac, mac_key_version FROM study_evidence WHERE id = ?",
                (evidence_id.replace("-", ""),),
            ).fetchone()
            if evidence_mac is None:
                evidence_mac = connection.execute(
                    "SELECT quote_mac, mac_key_version FROM study_evidence"
                ).fetchone()
            assert evidence_mac is not None and evidence_mac[0] is not None
        finally:
            connection.close()

        with _factory(client)() as db:
            db.execute(delete(DocumentAnchor))
            db.execute(delete(StudyEvidence))
            db.execute(delete(SourceUnit))
            db.commit()
        _restore_backup(client, package)

        with _factory(client)() as db:
            revision = db.get(SourceRevision, revision_id)
            assert revision is not None and revision.material_id == material_id
            unit = db.scalar(select(SourceUnit).where(SourceUnit.revision_id == revision_id))
            assert unit is not None and unit.text == "alpha = 1\nbeta = 2\n"
            anchor = db.get(DocumentAnchor, anchor_id)
            assert anchor is not None
            assert anchor.quote == expected_anchor["quote"]
            assert anchor.quote_mac == expected_anchor["quote_mac"]
            assert anchor.mac_key_version == expected_anchor["mac_key_version"]
            assert anchor.payload == expected_anchor["payload"]
            evidence = db.get(StudyEvidence, evidence_id)
            assert evidence is not None
            assert evidence.quote == expected_evidence["quote"]
            assert evidence.locator == expected_evidence["locator"]
            assert evidence.quote_mac == expected_evidence["quote_mac"]
            assert evidence.mac_key_version == expected_evidence["mac_key_version"]
            assert verify_quote_text(
                evidence.quote or "", evidence.quote_mac, evidence.mac_key_version or ""
            )
            assert verify_quote_text(
                anchor.quote or "", anchor.quote_mac, anchor.mac_key_version or ""
            )

        slice_first = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 9},
        )
        assert slice_first.status_code == 200, slice_first.text
        assert slice_first.json()["text"] == "alpha = 1"

        with _factory(client)() as db:
            db.execute(delete(SourceUnit).where(SourceUnit.revision_id == revision_id))
            db.commit()
        after_delete = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 9},
        )
        assert after_delete.status_code == 200, after_delete.text
        assert after_delete.json() == slice_first.json()

        with _factory(client)() as db:
            unit = db.scalar(select(SourceUnit).where(SourceUnit.revision_id == revision_id))
            assert unit is not None
            unit.text = "TAMPERED"
            db.commit()
        after_tamper = client.get(
            f"/api/v1/materials/{material_id}/source/units/code",
            params={"start": 0, "count": 9},
        )
        assert after_tamper.status_code == 200, after_tamper.text
        assert after_tamper.json() == slice_first.json()


def test_backup_source_units_are_source_only_marker_scan(tmp_path: Any) -> None:
    import io
    import zipfile

    from app.domain.models import (
        Material,
        SourceRevision,
        SourceUnit,
    )
    from app.services.source.locate import compute_line_starts

    client = _source_backup_client(tmp_path)
    with client:
        app = _app(client)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = str(client.post("/api/v1/courses", json={"title": "Scan"}).json()["id"])
        source_marker = "SOURCE-ONLY-MARKER"
        output_marker = "SYNTHETIC-OUTPUT-ATTACHMENT-MARKER"
        cell_text = f"print('{source_marker}')\n"
        raw_notebook = (
            '{"nbformat":4,"cells":[{"cell_type":"code","source":'
            + repr(cell_text)
            + ',"outputs":[{"text":["'
            + output_marker
            + '"]}],"attachments":{"a.svg":"<svg>"}}]}'
        ).encode()
        with app.state.session_factory() as db:
            blob = app.state.blobs.put(raw_notebook, session=db)
            material = Material(
                profile_id=profile_id,
                course_id=course_id,
                kind="notebook",
                title="Notebook scan",
                filename="scan.ipynb",
                blob_sha=blob.sha256,
                status="ready",
            )
            db.add(material)
            db.flush()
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
            db.add(revision)
            db.flush()
            import hashlib

            encoded = cell_text.encode()
            starts = compute_line_starts(cell_text)
            db.add(
                SourceUnit(
                    revision_id=revision.id,
                    unit_key="cell-0000",
                    profile_id=profile_id,
                    ordinal=0,
                    kind="notebook_code",
                    text=cell_text,
                    byte_length=len(encoded),
                    source_digest=hashlib.sha256(encoded).hexdigest(),
                    line_starts=starts,
                    line_count=len(starts),
                )
            )
            db.commit()
        package = _export_backup(client)
        database_bytes, connection = _inspect_backup_database(package, tmp_path)
        try:
            text = connection.execute("SELECT text FROM source_units").fetchone()[0]
            assert text == cell_text
            assert source_marker in text
            assert output_marker not in text
            assert output_marker.encode() not in database_bytes
        finally:
            connection.close()
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            blob_members = [
                archive.read(name) for name in archive.namelist() if name.startswith("blobs/")
            ]
            assert any(output_marker.encode() in member for member in blob_members)
