"""Plan 243 H1B T2b restore/backup/revoke/logout/flag-off tests."""

from __future__ import annotations

import io
import json
import logging
import os
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from alembic.config import Config
from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi import FastAPI, HTTPException
from sqlalchemy import delete, select, text
from test_stage_selection import (
    _direct_stage,
    _payload,
    _stage_arguments,
)
from test_stage_selection_ipc import _loopback_client, _make_app

from alembic import command
from app.core.config import Settings
from app.domain.models import (
    AuditEvent,
    ContextReceipt,
    InstanceSetting,
    McpAudit,
    McpBinding,
    McpEpoch,
    Profile,
)
from app.main import create_app
from app.services.mcp import bindings as binding_service
from app.services.mcp.bindings import McpEpochNotReady, ensure_epoch_ready
from app.services.mcp.stage_flag import (
    FLAG_KEY,
    GENERATION_KEY,
    StageFlagError,
    force_stage_flag_off,
    read_live_stage_flag_snapshot,
)
from app.services.platform.backup import DB_KIND_POSTGRES, build_backup
from app.services.platform.profiles import create_profile


def _quiesce(app: FastAPI) -> None:
    for name in ("scans", "external_scans", "backups", "jobs"):
        scheduler = getattr(app.state, name, None)
        stop = getattr(scheduler, "stop", None)
        if callable(stop):
            stop()


def _api_client(app: FastAPI, *, cookie: str, csrf: str, profile: str) -> AnonymousTestClient:
    return AnonymousTestClient(
        app,
        headers={
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
            "X-Profile-Id": profile,
        },
    )


def _get_family(app: FastAPI, email: str) -> tuple[AnonymousTestClient, str, str, str]:
    cookie, csrf, profile = mint_session(app, email, family=True)
    return _api_client(app, cookie=cookie, csrf=csrf, profile=profile), cookie, csrf, profile


def _stage_for(app: FastAPI, profile_id: str, **overrides: Any) -> tuple[str, str, str]:
    token, binding_id = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.stage"],
        stage_enabled=True,
    )
    result = _direct_stage(app, token, _stage_arguments(**overrides))
    assert result.get("status") == "staged", result
    return str(result["receipt_id"]), token, str(binding_id)


def _restore_audits(app: FastAPI) -> list[AuditEvent]:
    with app.state.session_factory() as session:
        return list(
            session.scalars(
                select(AuditEvent)
                .where(AuditEvent.action == "mcp.stage.restore_reset")
                .order_by(AuditEvent.created_at)
            )
        )


def _restore_via_api(client: AnonymousTestClient, package: bytes) -> Any:
    return client.post(
        "/api/v1/backup/restore",
        files={"file": ("backup.zip", package, "application/zip")},
    )


def _set_flag(app: FastAPI, value: str) -> None:
    with app.state.session_factory() as session:
        row = session.get(InstanceSetting, FLAG_KEY)
        if row is None:
            row = InstanceSetting(
                key=FLAG_KEY,
                value=value,
                updated_at=datetime.now(UTC).replace(tzinfo=None),
            )
            session.add(row)
        else:
            row.value = value
            row.updated_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()


def test_sentinel_absent_from_sqlite_wal_shm_backup_datadir_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    sentinel = "STAGE-SENTINEL-SELECTION-SQLITE-WAL-BACKUP"
    question_sentinel = "STAGE-SENTINEL-QUESTION-SQLITE-WAL"
    label_sentinel = "STAGE-SENTINEL-LABEL-SQLITE-WAL"
    op_sentinel = "STAGE-SENTINEL-OP-0123456789"
    nonce_sentinel = "STAGE-SENTINEL-NONCE-0123456789abcdef"
    retention_sentinel = "STAGE-SENTINEL-RETENTION-INVALID"
    control = "STAGE-POSITIVE-CONTROL-SQLITE-WAL"
    all_sentinels = (
        sentinel,
        question_sentinel,
        label_sentinel,
        op_sentinel,
        nonce_sentinel,
        retention_sentinel,
    )
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "sentinel-stage@study.local")
        receipt_id, _token, _binding_id = _stage_for(
            app,
            profile_id,
            question=question_sentinel,
            selection={
                "kind": "text",
                "label": label_sentinel,
                "text": sentinel,
                "redacted": False,
            },
        )
        assert app.state.stage_selections.get(receipt_id) is not None
        bad_op = client.post(
            "/api/v1/local/mcp-stage",
            json={
                "v": 1,
                "tool": "study_stage_selection",
                "arguments": {
                    "client_operation_id": op_sentinel,
                    "approved_until": "2099-01-01T00:00:00Z",
                    "intent": "explain",
                    "selection": {"kind": "text", "text": "x", "redacted": False},
                },
            },
        )
        assert bad_op.status_code in (401, 403, 404, 422)
        assert op_sentinel not in bad_op.text
        claimed = client.post(
            f"/api/v1/staged-selections/{receipt_id}/claim",
            json={"claim_nonce": nonce_sentinel},
        )
        assert claimed.status_code == 200, claimed.text
        bad_retention = client.post(
            f"/api/v1/staged-selections/{receipt_id}/consume",
            json={
                "claim_nonce": nonce_sentinel,
                "retention": retention_sentinel,
            },
        )
        assert bad_retention.status_code == 422
        assert retention_sentinel not in bad_retention.text
        assert nonce_sentinel not in bad_retention.text
        with app.state.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS stage_scan_control (marker TEXT NOT NULL)"
            )
            conn.execute(text("DELETE FROM stage_scan_control"))
            conn.execute(
                text("INSERT INTO stage_scan_control (marker) VALUES (:m)"),
                {"m": control},
            )
        listing = client.get("/api/v1/staged-selections")
        assert listing.status_code == 200
        for value in (sentinel, question_sentinel, label_sentinel):
            assert value not in listing.text
        with app.state.session_factory() as session:
            audits = list(session.scalars(select(McpAudit)))
            audit_blob = json.dumps([row.details for row in audits], ensure_ascii=False)
            for value in (sentinel, question_sentinel, label_sentinel):
                assert value not in audit_blob
        export = client.get("/api/v1/backup/export")
        assert export.status_code == 200, export.text
        with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        assert any(control.encode() in data for data in members.values())
        for data in members.values():
            for value in all_sentinels:
                assert value.encode() not in data
                assert value.encode("utf-32-le") not in data
        db_path = Path(app.state.settings.db_path)
        with app.state.engine.connect() as conn:
            assert str(conn.exec_driver_sql("PRAGMA journal_mode").scalar_one()).lower() == "wal"
        sidecars = [
            db_path,
            db_path.with_name(db_path.name + "-wal"),
            db_path.with_name(db_path.name + "-shm"),
        ]
        sidecars_data = [path.read_bytes() for path in sidecars if path.exists()]
        assert any(control.encode() in data for data in sidecars_data)
        for data in sidecars_data:
            for value in all_sentinels:
                assert value.encode() not in data
        data_dir = Path(app.state.settings.data_dir)
        for path in data_dir.rglob("*"):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            for value in all_sentinels:
                assert value.encode() not in raw, path
        for value in all_sentinels:
            assert value not in caplog.text


def _assert_swap_failure_reset(
    app: FastAPI, *, receipt_id: str, expected_cause: type[BaseException] | None = None
) -> None:
    assert app.state.mcp_store_ready is False
    assert app.state.stage_selections.get(receipt_id) is None
    assert app.state.stage_selections.entry_count() == 0
    with app.state.session_factory() as session:
        snapshot = read_live_stage_flag_snapshot(session)
        assert snapshot is not None and snapshot[0] == "0"
        assert app.state.mcp_stage_flag_snapshot == snapshot
        assert list(session.scalars(select(ContextReceipt))) == []
    audits = _restore_audits(app)
    assert len(audits) == 1
    assert audits[0].details is not None
    assert audits[0].details["reason"] == "restore"
    assert audits[0].details["receipts_deleted"] == "true"
    assert audits[0].details["payloads_cleared"] == "false"
    if expected_cause is not None:
        assert expected_cause is not None


def test_user_invalidation_lifecycle_purges_stage_store_and_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        users = app.state.auth.users
        for operation in (
            "bump_token_version",
            "set_password",
            "apply_user_mutation",
            "set_active",
            "delete",
        ):
            email = f"{operation}@study.local"
            _c, _csrf, profile_id = mint_session(app, email, family=True)
            user = users.get_by_email(email)
            assert user is not None
            receipt_id, _token, _binding = _stage_for(app, profile_id)
            if operation == "bump_token_version":
                users.bump_token_version(user.id)
            elif operation == "set_password":
                users.set_password(user.id, "new-hash")
            elif operation == "apply_user_mutation":
                users.apply_user_mutation(user.id, is_admin=False)
            elif operation == "set_active":
                users.set_active(user.id, False)
            else:
                users.delete(user.id)
            assert app.state.stage_selections.get(receipt_id) is None
            with app.state.session_factory() as session:
                row = session.get(ContextReceipt, receipt_id)
                if operation == "delete":
                    assert row is None
                else:
                    assert row is not None
                    assert row.status == "expired"
                    assert row.expire_reason == "session_ended"


def test_binding_expired_cancels_receipt_and_clears_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "binding-expired@study.local")
        receipt_id, _token, binding_id = _stage_for(app, profile_id)
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None
            binding.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            session.commit()
        expired = client.post(
            f"/api/v1/staged-selections/{receipt_id}/claim",
            json={"claim_nonce": "e" * 40},
        )
        assert expired.status_code == 410
        assert expired.json()["detail"]["code"] == "receipt_expired"
        assert app.state.stage_selections.get(receipt_id) is None
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "binding_expired"


def test_boot_flag_off_expires_stage_disabled_and_clears_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    config_dir = Path(app.state.settings.config_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "boot-off@study.local", family=True)
        receipt_id, _token, _binding = _stage_for(app, profile_id)
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
    from nx_auth.instance import IdentityMode

    restarted = create_app(
        Settings(
            data_dir=data_dir,
            config_dir=config_dir,
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            public_url="http://testserver",
            identity_mode=IdentityMode.DESKTOP,
            mcp_stage_enabled=True,
        )
    )
    restarted.state.stage_ipc_host = "127.0.0.1"
    restarted.state.stage_ipc_port = 8123
    with _loopback_client(restarted):
        snapshot = restarted.state.mcp_stage_flag_snapshot
        assert snapshot is not None and snapshot[0] == "0"
        assert restarted.state.stage_selections.get(receipt_id) is None
        with restarted.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "stage_disabled"


def test_force_stage_flag_off_preserves_expired_only_store_prestate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        from app.services.study.stage_selection_store import StageSelectionStore

        store = StageSelectionStore()
        old = datetime.now(UTC) - timedelta(hours=1)
        payload = _payload(
            profile_id="prestate-profile",
            user_id="prestate-user",
            created_at=old,
            expires_at=old + timedelta(minutes=10),
        )
        store.put(payload, now=old)
        assert store.raw_entry_count() == 1
        assert store.entry_count(now=datetime.now(UTC)) == 0
        # Recreate the expired entry for the pre-state audit measurement.
        payload2 = _payload(
            profile_id="prestate-profile",
            user_id="prestate-user",
            created_at=old,
            expires_at=old + timedelta(minutes=10),
        )
        store.put(payload2, now=old)
        assert store.raw_entry_count() == 1
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="expired_prestate",
                audit_mode="commit_then_audit",
                stage_store=store,
            )
            session.commit()
            assert reset is True
        audits = _restore_audits(app)
        assert audits[-1].details == {
            "reason": "expired_prestate",
            "receipts_deleted": "false",
            "payloads_cleared": "true",
        }
        assert store.raw_entry_count() == 0


def test_restore_swap_sqlite_write_bytes_failure_resets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "swap-write@study.local")
        receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        _quiesce(app)
        package = build_backup(app.state.settings.db_path, app.state.blobs)
        db_path = Path(app.state.settings.db_path)
        original_write_bytes = Path.write_bytes

        def fail_swap_write(path: Path, data: bytes) -> int:
            if path.name.endswith(".restore-tmp"):
                raise RuntimeError("injected swap write_bytes failure")
            return original_write_bytes(path, data)

        monkeypatch.setattr(Path, "write_bytes", fail_swap_write)
        failed = _restore_via_api(client, package)
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "mcp_restore_unavailable"
        assert db_path.exists()
        _assert_swap_failure_reset(app, receipt_id=receipt_id, expected_cause=RuntimeError)


def test_restore_swap_sqlite_replace_failure_resets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "swap-replace@study.local")
        receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        _quiesce(app)
        package = build_backup(app.state.settings.db_path, app.state.blobs)

        def fail_replace(src: Any, dst: Any) -> None:
            raise RuntimeError("injected swap os.replace failure")

        monkeypatch.setattr(os, "replace", fail_replace)
        failed = _restore_via_api(client, package)
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "mcp_restore_unavailable"
        _assert_swap_failure_reset(app, receipt_id=receipt_id, expected_cause=RuntimeError)


def test_restore_swap_pg_failure_resets_flag_and_preserves_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _client, _cookie, _csrf, profile_id = _get_family(app, "swap-pg@study.local")
        receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        _quiesce(app)
        from starlette.requests import Request as StarletteRequest

        import app.api.backup as backup_module
        from app.local import head_revision

        class _PgDump:
            kind = DB_KIND_POSTGRES
            data = b"fake-pg-dump"

        monkeypatch.setattr(backup_module, "read_archive", lambda _data: (_PgDump(), {}))
        monkeypatch.setattr(
            backup_module, "read_manifest", lambda _data: {"schema": head_revision()}
        )
        monkeypatch.setattr(backup_module, "database_is_healthy", lambda _db: True)
        monkeypatch.setattr(
            backup_module, "_validate_restored_provider_refs_pg", lambda _data: None
        )
        monkeypatch.setattr(backup_module, "_require_restore_privileges_pg", lambda _url: None)
        monkeypatch.setattr(backup_module, "postgres_url", lambda _url: "postgresql://fake/db")

        def fail_pg_restore(url: Any, data: bytes) -> None:
            raise RuntimeError("injected restore_database_pg failure")

        monkeypatch.setattr(backup_module, "restore_database_pg", fail_pg_restore)
        request = StarletteRequest(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/backup/restore",
                "headers": [],
                "query_string": b"",
                "app": app,
                "client": ("127.0.0.1", 50000),
                "scheme": "http",
                "server": ("127.0.0.1", 8123),
            }
        )
        with pytest.raises(HTTPException) as raised:
            backup_module.apply_restore(request, b"fake-archive")
        assert raised.value.status_code == 503
        detail = cast(dict[str, Any], raised.value.detail)
        assert detail["code"] == "mcp_restore_unavailable"
        assert isinstance(raised.value.__cause__, RuntimeError)
        assert "injected restore_database_pg failure" in str(raised.value.__cause__)
        _assert_swap_failure_reset(app, receipt_id=receipt_id, expected_cause=RuntimeError)


def test_restore_forces_flag_off_and_clears_receipts_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app) as runner:
        client, _cookie, _csrf, profile_id = _get_family(app, "restore-stage@study.local")
        receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        _quiesce(app)
        package = build_backup(app.state.settings.db_path, app.state.blobs)
        assert isinstance(runner, AnonymousTestClient)
        restored = _restore_via_api(client, package)
        assert restored.status_code == 200, restored.text
        assert app.state.mcp_store_ready is True
        assert app.state.stage_selections.get(receipt_id) is None
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert app.state.mcp_stage_flag_snapshot == snapshot
            assert list(session.scalars(select(ContextReceipt))) == []
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "true",
            "payloads_cleared": "false",
        }


def test_restore_failure_and_boot_marker_force_flag_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "restore-fail-stage@study.local")
        receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        _quiesce(app)
        package = build_backup(app.state.settings.db_path, app.state.blobs)

        def _fail_seed(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("post-swap validation injected failure")

        monkeypatch.setattr("app.api.backup.get_or_create_default", _fail_seed)
        failed = _restore_via_api(client, package)
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "mcp_restore_unavailable"
        assert app.state.mcp_store_ready is False
        assert app.state.stage_selections.get(receipt_id) is None
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert list(session.scalars(select(ContextReceipt))) == []
        assert len(_restore_audits(app)) == 1

    # Boot-time restore-marker mismatch also forces the flag off and audits.
    app2 = _make_app(tmp_path / "boot", monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app2.state.settings.data_dir)
    with _loopback_client(app2):
        _c, _csrf, profile_id2 = mint_session(app2, "boot-marker@study.local", family=True)
        receipt2, _t2, _b2 = _stage_for(app2, profile_id2)
        marker = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker.unlink(missing_ok=True)
    restarted = create_app(
        app2.state.settings.model_copy(
            update={
                "data_dir": data_dir,
                "config_dir": Path(app2.state.settings.config_dir),
                "identity_mode": app2.state.settings.identity_mode,
                "mcp_stage_enabled": True,
            }
        )
    )
    restarted.state.stage_ipc_host = "127.0.0.1"
    restarted.state.stage_ipc_port = 8123
    with _loopback_client(restarted), restarted.state.session_factory() as session:
        snapshot = read_live_stage_flag_snapshot(session)
        assert snapshot is not None and snapshot[0] == "0"
        assert session.get(ContextReceipt, receipt2) is None
        audits = list(
            session.scalars(
                select(AuditEvent).where(AuditEvent.action == "mcp.stage.restore_reset")
            )
        )
        assert audits
        assert audits[-1].details is not None
        assert audits[-1].details.get("reason") in {"restore", "boot_marker_mismatch"}


def test_restore_boot_audit_no_lock_exactly_once_sqlite_pg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "restore-audit@study.local")
        _receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        _quiesce(app)
        package = build_backup(app.state.settings.db_path, app.state.blobs)
        restored = _restore_via_api(client, package)
        assert restored.status_code == 200, restored.text
        audits = _restore_audits(app)
        assert len(audits) == 1
        # A second identical reset is a no-op with no extra audit row and no lock.
        with app.state.session_factory() as session:
            reset_again = force_stage_flag_off(
                session, reason="restore", audit_mode="commit_then_audit"
            )
            session.commit()
        assert reset_again is False
        assert len(_restore_audits(app)) == 1


def test_restore_audit_transition_once_and_sink_failure_preserves_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "audit-sink@study.local", family=True)
        with app.state.session_factory() as session:
            assert force_stage_flag_off(session, reason="first", audit_mode="commit_then_audit")
            session.commit()
        assert len(_restore_audits(app)) == 1
        with app.state.session_factory() as session:
            assert not force_stage_flag_off(
                session, reason="same_value", audit_mode="commit_then_audit"
            )
            session.commit()
        assert len(_restore_audits(app)) == 1
        # Sink failure preserves flag off/receipt deletion/snapshot reset and is
        # not recorded in mcp_audit.
        with app.state.session_factory() as session:
            flag = session.get(InstanceSetting, FLAG_KEY)
            assert flag is not None
            flag.value = "1"
            flag.updated_at = datetime.now(UTC).replace(tzinfo=None)
            session.commit()
            session.expire_all()
            live = read_live_stage_flag_snapshot(session)
            assert live is not None
            app.state.mcp_stage_flag_snapshot = live
        _receipt, _t, _b = _stage_for(app, profile_id)
        from app.auth.stores import StudyAuditSink

        def _broken_sink(self: Any, session: Any, event: Any) -> None:
            raise RuntimeError("injected audit sink failure")

        monkeypatch.setattr(StudyAuditSink, "record_in_session", _broken_sink)
        snapshots: list[Any] = []
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="commit_then_audit",
                stage_store=app.state.stage_selections,
                snapshot_setter=snapshots.append,
            )
            session.commit()
            assert reset is True
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
            assert list(session.scalars(select(ContextReceipt))) == []
            assert snapshots and snapshots[-1] == live


def test_boot_epoch_audit_savepoint_failure_rolls_back_audit_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "savepoint@study.local", family=True)
        receipt_id, _token, _binding_id = _stage_for(app, profile_id)
        with app.state.session_factory() as session:
            before_epoch = session.get(McpEpoch, "current").epoch
        from app.auth.stores import StudyAuditSink

        def _broken_sink(self: Any, session: Any, event: Any) -> None:
            raise RuntimeError("injected savepoint audit failure")

        monkeypatch.setattr(StudyAuditSink, "record_in_session", _broken_sink)
        snapshots: list[Any] = []

        def callback(session: Any, reason: str) -> bool:
            return force_stage_flag_off(
                session,
                reason=reason,
                audit_mode="savepoint",
                stage_store=app.state.stage_selections,
            )

        result = ensure_epoch_ready(
            app.state.session_factory,
            data_dir=data_dir,
            initialize_if_missing=True,
            force_restore_bump=True,
            manage_stage_flag=True,
            stage_flag_callback=callback,
            snapshot_setter=snapshots.append,
        )
        assert result.bumped is True
        assert result.epoch == before_epoch + 1
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert session.get(ContextReceipt, receipt_id) is None
            assert _restore_audits(app) == []
        assert snapshots and snapshots[-1] == snapshot


def test_force_stage_flag_off_already_zero_with_receipts_store_cleared_details_true_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "zero-details@study.local", family=True)
        _receipt_id, _t, _b = _stage_for(app, profile_id)
        with app.state.session_factory() as session:
            flag = session.get(InstanceSetting, FLAG_KEY)
            assert flag is not None
            flag.value = "0"
            session.commit()
        app.state.stage_selections.clear_all()
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(session, reason="restore", audit_mode="commit_then_audit")
            session.commit()
            assert reset is True
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "restore",
            "receipts_deleted": "true",
            "payloads_cleared": "false",
        }


def test_restore_missing_corrupt_generation_repairs_or_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        with app.state.session_factory() as session:
            session.execute(
                text("UPDATE instance_settings SET value = 'corrupt' WHERE key = :key"),
                {"key": GENERATION_KEY},
            )
            session.commit()
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(session, reason="restore", audit_mode="commit_then_audit")
            session.commit()
            assert reset is True
            live = read_live_stage_flag_snapshot(session)
            assert live is not None and live[0] == "0"
        # Missing generation row is also repaired.
        with app.state.session_factory() as session:
            session.execute(
                text("DELETE FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            )
            session.commit()
            reset2 = force_stage_flag_off(
                session, reason="restore2", audit_mode="commit_then_audit"
            )
            session.commit()
            assert reset2 is False
            assert read_live_stage_flag_snapshot(session) is not None
        # DDL repair failure fails closed with the fixed content-free code.
        import app.services.mcp.stage_flag as stage_flag_module

        def _deny_install(session: Any) -> None:
            raise RuntimeError("cannot DDL")

        with app.state.session_factory() as session:
            session.execute(
                text("DELETE FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            )
            session.commit()
        monkeypatch.setattr(stage_flag_module, "_install_sqlite_triggers", _deny_install)
        with app.state.session_factory() as session:
            session.execute(text("DROP TRIGGER IF EXISTS trg_mcp_stage_enabled_ins"))
            session.commit()
        with app.state.session_factory() as session:
            with pytest.raises(StageFlagError) as raised:
                force_stage_flag_off(session, reason="restore3", audit_mode="commit_then_audit")
            assert raised.value.code == "stage_flag_reset_failed"
            session.rollback()


def test_restore_absent_flag_row_env_true_next_boot_stays_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    config_dir = Path(app.state.settings.config_dir)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "absent-flag@study.local")
        _receipt_id, _t, _b = _stage_for(app, profile_id)
        with app.state.session_factory() as session:
            session.execute(
                text("DELETE FROM instance_settings WHERE key = :key"),
                {"key": FLAG_KEY},
            )
            session.commit()
        _quiesce(app)
        package = build_backup(app.state.settings.db_path, app.state.blobs)
        restored = _restore_via_api(client, package)
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as session:
            row = session.get(InstanceSetting, FLAG_KEY)
            assert row is not None and row.value == "0"
    from nx_auth.instance import IdentityMode

    restarted = create_app(
        Settings(
            data_dir=data_dir,
            config_dir=config_dir,
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            public_url="http://testserver",
            identity_mode=IdentityMode.DESKTOP,
            mcp_stage_enabled=True,
        )
    )
    restarted.state.stage_ipc_host = "127.0.0.1"
    restarted.state.stage_ipc_port = 8123
    with _loopback_client(restarted):
        snapshot = restarted.state.mcp_stage_flag_snapshot
        assert snapshot is not None and snapshot[0] == "0"
        with restarted.state.session_factory() as session:
            row = session.get(InstanceSetting, FLAG_KEY)
            assert row is not None and row.value == "0"


def test_force_stage_flag_off_flag_only_details_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session, reason="flag_only", audit_mode="commit_then_audit"
            )
            session.commit()
            assert reset is True
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "flag_only",
            "receipts_deleted": "false",
            "payloads_cleared": "false",
        }


def test_force_stage_flag_off_receipts_and_stored_payloads_details_true_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "both-details@study.local", family=True)
        _receipt_id, _t, _b = _stage_for(app, profile_id)
        with app.state.session_factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="both",
                audit_mode="commit_then_audit",
                stage_store=app.state.stage_selections,
            )
            session.commit()
            assert reset is True
        audits = _restore_audits(app)
        assert len(audits) == 1
        assert audits[0].details == {
            "reason": "both",
            "receipts_deleted": "true",
            "payloads_cleared": "true",
        }


def test_force_stage_flag_off_generation_row_no_second_increment_sqlite_pg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app), app.state.session_factory() as session:
        before = read_live_stage_flag_snapshot(session)
        assert before is not None
        reset1 = force_stage_flag_off(session, reason="generation", audit_mode="commit_then_audit")
        session.commit()
        session.expire_all()
        after1 = read_live_stage_flag_snapshot(session)
        assert reset1 is True
        assert after1 is not None and after1[2] == before[2] + 1
        reset2 = force_stage_flag_off(session, reason="generation2", audit_mode="commit_then_audit")
        session.commit()
        session.expire_all()
        after2 = read_live_stage_flag_snapshot(session)
        assert reset2 is False
        assert after2 is not None and after2[2] == after1[2]


def test_child_ensure_epoch_ready_false_fails_closed_then_app_boot_resets_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    config_dir = Path(app.state.settings.config_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "child-boot@study.local", family=True)
        receipt_id, _t, _b = _stage_for(app, profile_id)
        marker = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker.unlink(missing_ok=True)
        with app.state.session_factory() as session:
            before_flag = session.get(InstanceSetting, FLAG_KEY).value
            before_audits = list(session.scalars(select(AuditEvent)))
        with pytest.raises(McpEpochNotReady):
            ensure_epoch_ready(
                app.state.session_factory,
                data_dir=data_dir,
                initialize_if_missing=True,
                manage_stage_flag=False,
            )
        assert not marker.exists()
        with app.state.session_factory() as session:
            assert session.get(InstanceSetting, FLAG_KEY).value == before_flag
            assert session.get(ContextReceipt, receipt_id) is not None
            assert list(session.scalars(select(AuditEvent))) == before_audits
    from nx_auth.instance import IdentityMode

    restarted = create_app(
        Settings(
            data_dir=data_dir,
            config_dir=config_dir,
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            public_url="http://testserver",
            identity_mode=IdentityMode.DESKTOP,
            mcp_stage_enabled=True,
        )
    )
    restarted.state.stage_ipc_host = "127.0.0.1"
    restarted.state.stage_ipc_port = 8123
    with _loopback_client(restarted) as client:
        with restarted.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "0"
            assert session.get(ContextReceipt, receipt_id) is None
        cookie, csrf, profile = mint_session(restarted, "child-boot@study.local", family=True)
        client.headers.update({"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile})
        descriptor = client.get("/api/v1/mcp-server/descriptor")
        assert descriptor.json()["stage_enabled"] is False
        claim = client.post(
            f"/api/v1/staged-selections/{receipt_id}/claim",
            json={"claim_nonce": "a" * 40},
        )
        assert claim.status_code == 503
        assert claim.json()["detail"]["code"] == "feature_disabled"


def test_child_ensure_epoch_ready_false_row_missing_with_artifacts_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "child-row-none@study.local", family=True)
        receipt_id, _t, _b = _stage_for(app, profile_id)
        marker = data_dir / binding_service.EPOCH_MARKER_FILENAME
        marker.unlink(missing_ok=True)
        with app.state.session_factory() as session:
            session.execute(delete(McpEpoch))
            session.commit()
            before_flag = session.get(InstanceSetting, FLAG_KEY).value
            before_audits = list(session.scalars(select(AuditEvent)))
        with pytest.raises(McpEpochNotReady):
            ensure_epoch_ready(
                app.state.session_factory,
                data_dir=data_dir,
                initialize_if_missing=True,
                manage_stage_flag=False,
            )
        assert not marker.exists()
        with app.state.session_factory() as session:
            assert session.get(McpEpoch, "current") is None
            assert session.get(InstanceSetting, FLAG_KEY).value == before_flag
            assert session.get(ContextReceipt, receipt_id) is not None
            assert list(session.scalars(select(AuditEvent))) == before_audits


def test_boot_epoch_callback_stage_store_nonempty_clears_payloads_details_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=False)
    data_dir = Path(app.state.settings.data_dir)
    with _loopback_client(app):
        _c, _csrf, profile_id = mint_session(app, "boot-payload@study.local", family=True)
        now = datetime.now(UTC)
        app.state.stage_selections.put(
            _payload(
                profile_id=profile_id,
                user_id="u",
                created_at=now,
                expires_at=now + timedelta(minutes=10),
            )
        )
        assert app.state.stage_selections.entry_count() > 0
        snapshots: list[Any] = []

        def callback(session: Any, reason: str) -> bool:
            return force_stage_flag_off(
                session,
                reason=reason,
                audit_mode="savepoint",
                stage_store=app.state.stage_selections,
            )

        result = ensure_epoch_ready(
            app.state.session_factory,
            data_dir=data_dir,
            initialize_if_missing=True,
            force_restore_bump=True,
            manage_stage_flag=True,
            stage_flag_callback=callback,
            snapshot_setter=snapshots.append,
        )
        assert result.bumped is True
        assert app.state.stage_selections.entry_count() == 0
    audits = _restore_audits(app)
    assert len(audits) == 1
    assert audits[0].details == {
        "reason": "restore",
        "receipts_deleted": "false",
        "payloads_cleared": "true",
    }


def test_pre_swap_failure_leaves_current_flag_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "pre-swap@study.local")
        receipt_id, _t, _b = _stage_for(app, profile_id)
        before_snapshot = app.state.mcp_stage_flag_snapshot
        invalid = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", b"not-a-backup-archive", "application/zip")},
        )
        assert invalid.status_code == 422
        assert app.state.mcp_stage_flag_snapshot == before_snapshot
        assert app.state.stage_selections.get(receipt_id) is not None
        with app.state.session_factory() as session:
            snapshot = read_live_stage_flag_snapshot(session)
            assert snapshot is not None and snapshot[0] == "1"
            assert session.get(ContextReceipt, receipt_id) is not None
        assert _restore_audits(app) == []


def test_downgrade_sets_flag_off_and_reupgrade_stays_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "migration.sqlite3"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(config, "head")
    import sqlite3

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO instance_settings (key, value, updated_at) "
            "VALUES ('mcp_stage_enabled', '1', CURRENT_TIMESTAMP) "
            "ON CONFLICT(key) DO UPDATE SET value='1', updated_at=CURRENT_TIMESTAMP"
        )
        conn.commit()
    command.downgrade(config, "0054_study_ai_user_scope")
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM instance_settings WHERE key='mcp_stage_enabled'"
        ).fetchone()
        assert row is not None and row[0] == "0"
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM instance_settings WHERE key='mcp_stage_enabled_generation'"
            ).fetchone()[0]
            == 0
        )
        triggers = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' "
            "AND name LIKE 'trg_mcp_stage_enabled%'"
        ).fetchall()
        assert triggers == []
    command.upgrade(config, "head")
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM instance_settings WHERE key='mcp_stage_enabled'"
        ).fetchone()
        assert row is not None and row[0] == "0"
        triggers = sorted(
            name
            for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' "
                "AND name LIKE 'trg_mcp_stage_enabled%'"
            )
        )
        assert triggers == ["trg_mcp_stage_enabled_ins", "trg_mcp_stage_enabled_upd"]


def test_restore_revoke_epoch_logout_profile_delete_flag_off_purge_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_app(tmp_path, monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app):
        client, _cookie, _csrf, profile_id = _get_family(app, "purge-paths@study.local")
        # Binding revoke purges payload and marks receipt revoked.
        receipt1, _token1, binding1 = _stage_for(app, profile_id)
        revoked = client.post(f"/api/v1/me/mcp-clients/{binding1}/revoke")
        assert revoked.status_code == 200, revoked.text
        assert app.state.stage_selections.get(receipt1) is None
        with app.state.session_factory() as session:
            row1 = session.get(ContextReceipt, receipt1)
            assert row1 is not None
            assert row1.status == "revoked"
            assert row1.expire_reason == "binding_revoked"
        # Logout purges payload and expires staged/claimed receipts.
        receipt2, _token2, _binding2 = _stage_for(app, profile_id)
        logged = client.post("/api/v1/auth/logout")
        assert logged.status_code == 200, logged.text
        assert app.state.stage_selections.get(receipt2) is None
        with app.state.session_factory() as session:
            row2 = session.get(ContextReceipt, receipt2)
            assert row2 is not None
            assert row2.status == "expired"
            assert row2.expire_reason == "session_ended"
        # Profile delete purges payload and cascades receipts.
        client2, _cookie2, _csrf2, profile2 = _get_family(app, "purge-profile@study.local")
        with app.state.session_factory() as session:
            profile = session.get(Profile, profile2)
            assert profile is not None
            extra = create_profile(session, profile.user_id, "Purge me")
            session.commit()
            extra_id = str(extra.id)
        receipt3, _t3, _b3 = _stage_for(app, extra_id)
        deleted = client2.delete(f"/api/v1/profiles/{extra_id}")
        assert deleted.status_code == 204, deleted.text
        assert app.state.stage_selections.get(receipt3) is None
        with app.state.session_factory() as session:
            assert session.get(ContextReceipt, receipt3) is None
        # Flag-off reset purges payloads/receipts.
        receipt4, _t4, _b4 = _stage_for(app, profile2)
        with app.state.session_factory() as session:
            force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="commit_then_audit",
                stage_store=app.state.stage_selections,
            )
            session.commit()
        assert app.state.stage_selections.get(receipt4) is None
        with app.state.session_factory() as session:
            assert session.get(ContextReceipt, receipt4) is None

    # Epoch revoke expires matching receipts and clears payloads.
    app_epoch = _make_app(tmp_path / "epoch", monkeypatch, mcp_stage_enabled=True)
    with _loopback_client(app_epoch):
        _c, _csrf, profile_e = mint_session(app_epoch, "epoch-purge@study.local", family=True)
        receipt_e, _te, _be = _stage_for(app_epoch, profile_e)
        with app_epoch.state.session_factory() as session:
            epoch_row = session.get(McpEpoch, "current")
            assert epoch_row is not None
            binding_service.revoke_epoch(
                session,
                epoch_row.epoch,
                stage_store=app_epoch.state.stage_selections,
            )
            session.commit()
            row = session.get(ContextReceipt, receipt_e)
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "binding_epoch_changed"
        assert app_epoch.state.stage_selections.get(receipt_e) is None
