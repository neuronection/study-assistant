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
    for name in ("scans", "external_scans", "backups"):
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
