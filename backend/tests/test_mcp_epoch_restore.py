"""MCP epoch/restore-marker fail-closed and backup-restore tests (plan 258 T3.1)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from alembic.config import Config
from conftest import AnonymousTestClient, mint_binding_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nx_auth.cookies import cookie_names
from nx_auth.tokens import AuthMode, TokenKind, mint_token, sha256_hex
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from alembic import command
from app.core.config import Settings
from app.domain.models import (
    AuthSession,
    McpBinding,
    McpEpoch,
    McpPairingCode,
    McpPayload,
    McpReceipt,
    McpReplay,
    McpRevocation,
    Profile,
    User,
)
from app.main import create_app
from app.services.mcp import bindings as binding_service
from app.services.mcp.bindings import (
    McpEpochNotReady,
    McpStoreUnavailable,
    ensure_epoch_ready,
    marker_path,
    recover_after_restore,
)
from app.services.mcp.stage_flag import force_stage_flag_off
from app.services.platform.backup import build_backup


def _stage_callback(session: Any, reason: str) -> bool:
    return force_stage_flag_off(
        session,
        reason=reason,
        audit_mode="savepoint",
    )


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        public_url="http://testserver",
    )


def _quiesce_background(app: FastAPI) -> None:
    for name in ("scans", "external_scans", "backups", "jobs"):
        scheduler = getattr(app.state, name, None)
        stop = getattr(scheduler, "stop", None)
        if callable(stop):
            stop()


def _migrated_factory(tmp_path: Path) -> tuple[Any, Path]:
    db_path = tmp_path / "study.sqlite3"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(config, "head")
    from app.storage.db import make_engine, make_session_factory

    engine = make_engine(db_path)
    return make_session_factory(engine), db_path


def test_ensure_epoch_ready_fails_closed_uninitialized_and_unavailable(
    tmp_path: Path,
) -> None:
    factory, _db = _migrated_factory(tmp_path)
    with pytest.raises(McpEpochNotReady):
        ensure_epoch_ready(factory, data_dir=tmp_path, initialize_if_missing=False)

    class BrokenFactory:
        def __call__(self) -> Any:
            raise OperationalError("SELECT", {}, Exception("store down"))

    with pytest.raises(McpStoreUnavailable):
        ensure_epoch_ready(
            cast(Any, BrokenFactory()), data_dir=tmp_path, initialize_if_missing=True
        )


def test_initialize_bump_revokes_bindings_clears_replay_pairs_and_marks_artifacts(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    settings = app.state.settings
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    token, binding_id = mint_binding_token(app, profile_id=profile_id)
    with app.state.session_factory() as session:
        epoch_row = session.get(McpEpoch, "current")
        assert epoch_row is not None
        old_epoch = epoch_row.epoch
        assert binding_service.claim_replay(
            session,
            binding_id,
            "jti-1",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        profile = session.get(Profile, profile_id)
        assert profile is not None
        session.add_all(
            [
                McpReceipt(
                    binding_id=binding_id,
                    receipt_hash="1" * 64,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                ),
                McpPayload(
                    binding_id=binding_id,
                    payload_hash="2" * 64,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                ),
            ]
        )
        _pair_row, pair_code = binding_service.pair_client(
            session,
            user_id=profile.user_id,
            profile_id=profile_id,
            client_id="pending-pair",
            client_kind="harness",
            scopes=["study.read"],
        )
        session.commit()
    assert marker_path(settings.data_dir).is_file()

    result = ensure_epoch_ready(
        app.state.session_factory,
        data_dir=settings.data_dir,
        expected_epoch=old_epoch + 5,
        manage_stage_flag=True,
        stage_flag_callback=_stage_callback,
    )
    assert result.bumped is True
    assert result.epoch == old_epoch + 1
    with app.state.session_factory() as session:
        assert session.get(McpEpoch, "current").epoch == old_epoch + 1
        binding = session.get(McpBinding, binding_id)
        assert binding is not None and binding.revoked_at is not None
        assert list(session.scalars(select(McpReplay))) == []
        assert list(session.scalars(select(McpPairingCode))) == []
        assert list(session.scalars(select(McpReceipt))) == []
        assert list(session.scalars(select(McpPayload))) == []
        kinds = {row.kind for row in session.scalars(select(McpRevocation))}
        assert {
            "epoch",
            "binding",
            "family",
            "receipt",
            "payload",
            "replay",
        } <= kinds
        for artifact_kind in ("family", "receipt", "payload"):
            assert binding_service.is_revoked(session, artifact_kind, "*")
        assert binding_service.is_epoch_revoked(session, old_epoch)
        try:
            binding_service.verify_binding_token(session, token)
            raise AssertionError("old binding must be rejected after epoch bump")
        except binding_service.McpError as error:
            assert error.code == "unauthorized"
    # Restored old pairing code is no longer exchangeable.
    with app.state.session_factory() as session, pytest.raises(binding_service.McpError):
        binding_service.exchange_pairing_code(
            session,
            code=pair_code,
            client_id="pending-pair",
            client_kind="harness",
        )


def test_lifespan_initializes_epoch_and_fails_boot_when_store_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app):
        pass
    assert app.state.mcp_epoch.epoch == 1
    assert marker_path(tmp_path).is_file()

    app2 = create_app(_settings(tmp_path / "other"))
    monkeypatch.setattr(
        "app.services.mcp.bindings.ensure_epoch_ready",
        lambda *args, **kwargs: (_ for _ in ()).throw(McpStoreUnavailable("store unavailable")),
    )
    with pytest.raises(McpStoreUnavailable), TestClient(app2):
        pass


def test_real_backup_restore_bumps_epoch_and_rejects_old_bindings(
    tmp_path: Path,
) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token_a, binding_a = mint_binding_token(
            app, profile_id=profile_id, client_id="before-backup"
        )
        kit = app.state.auth
        now = datetime.now(UTC)
        jti = str(uuid.uuid4())
        with app.state.session_factory() as session:
            profile = session.get(Profile, profile_id)
            assert profile is not None
            user = session.get(User, profile.user_id)
            assert user is not None
            before_token_version = user.token_version
            family = AuthSession(
                user_id=user.id,
                refresh_jti_hash=sha256_hex(jti),
                expires_at=now + timedelta(days=1),
                absolute_expires_at=now + timedelta(days=7),
            )
            session.add(family)
            session.flush()
            family_id = family.id
            user_id = user.id
            refresh_token = mint_token(
                kit.ring,
                kit.config,
                kind=TokenKind.REFRESH,
                sub=user_id,
                ver=before_token_version,
                auth_mode=AuthMode.PASSWORD,
                family_id=family_id,
                jti=jti,
            )
            binding_row = session.get(McpBinding, binding_a)
            assert binding_row is not None
            session.add_all(
                [
                    McpReceipt(
                        binding_id=binding_a,
                        receipt_hash="3" * 64,
                        expires_at=now + timedelta(minutes=5),
                    ),
                    McpPayload(
                        binding_id=binding_a,
                        payload_hash="4" * 64,
                        expires_at=now + timedelta(minutes=5),
                    ),
                    McpReplay(
                        binding_id=binding_a,
                        jti="jti-a",
                        epoch=binding_row.epoch,
                        expires_at=now + timedelta(minutes=5),
                    ),
                ]
            )
            binding_service.pair_client(
                session,
                user_id=user_id,
                profile_id=profile_id,
                client_id="pre-backup-pair",
                client_kind="harness",
                scopes=["study.read"],
            )
            session.commit()
            before_epoch = session.get(McpEpoch, "current").epoch
        _quiesce_background(app)
        backup_bytes = build_backup(app.state.settings.db_path, app.state.blobs)
        token_b, binding_b = mint_binding_token(
            app, profile_id=profile_id, client_id="after-backup"
        )
        with app.state.session_factory() as session:
            assert binding_service.claim_replay(
                session,
                binding_b,
                "jti-b",
                expires_at=datetime.now(UTC) + timedelta(minutes=5),
            )
            session.commit()

        restored = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", backup_bytes, "application/zip")},
        )
        assert restored.status_code == 200, restored.text
        assert app.state.mcp_store_ready is True

        # Old restored access session and refresh family are genuinely rejected.
        assert client.get("/api/v1/auth/me").status_code == 401
        refresh_name = cookie_names(kit.config).refresh
        refresh_client = AnonymousTestClient(
            app,
            headers={
                "Cookie": f"{refresh_name}={refresh_token}",
                "Origin": "http://testserver",
            },
        )
        assert refresh_client.post("/api/v1/auth/refresh").status_code == 401

        with app.state.session_factory() as session:
            epoch_row = session.get(McpEpoch, "current")
            assert epoch_row is not None
            assert epoch_row.epoch > before_epoch
            restored_a = session.get(McpBinding, binding_a)
            assert restored_a is not None and restored_a.revoked_at is not None
            assert session.get(McpBinding, binding_b) is None
            assert list(session.scalars(select(McpReplay))) == []
            assert list(session.scalars(select(McpPairingCode))) == []
            assert list(session.scalars(select(McpReceipt))) == []
            assert list(session.scalars(select(McpPayload))) == []
            assert (
                list(session.scalars(select(AuthSession).where(AuthSession.revoked_at.is_(None))))
                == []
            )
            user = session.get(User, user_id)
            assert user is not None and user.token_version > before_token_version
            kinds = {row.kind for row in session.scalars(select(McpRevocation))}
            assert {"epoch", "family", "receipt", "payload"} <= kinds
            for artifact_kind in ("family", "receipt", "payload"):
                assert binding_service.is_revoked(session, artifact_kind, "*")
            for token in (token_a, token_b):
                try:
                    binding_service.verify_binding_token(session, token)
                    raise AssertionError("restored old binding must be rejected")
                except binding_service.McpError:
                    pass


def test_restore_marker_mismatch_at_lifespan_and_stdio_open(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token, binding_id = mint_binding_token(app, profile_id=profile_id)
        with app.state.session_factory() as session:
            binding = session.get(McpBinding, binding_id)
            assert binding is not None and binding.revoked_at is None
        marker = marker_path(tmp_path)
        assert marker.is_file()
        # A deployment restore marker newer than the DB (e.g. restored DB
        # snapshot) must trigger the bump/revocation before serving.
        marker.write_text(
            json.dumps({"marker": "newer-deployment-marker", "epoch": 2}),
            encoding="utf-8",
        )

    backend = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["SA_DATA_DIR"] = str(tmp_path)
    env["SA_CONFIG_DIR"] = str(tmp_path / "config")
    env["SA_MCP_BINDING_TOKEN"] = token
    result = subprocess.run(
        [sys.executable, "-m", "studyassistant", "mcp"],
        cwd=str(backend),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert "epoch_unavailable" in result.stderr
    assert token not in result.stderr

    new_app = create_app(_settings(tmp_path))
    with TestClient(new_app):
        pass
    with new_app.state.session_factory() as session:
        epoch_row = session.get(McpEpoch, "current")
        assert epoch_row is not None and epoch_row.epoch == 2
        binding = session.get(McpBinding, binding_id)
        assert binding is not None and binding.revoked_at is not None


def test_missing_epoch_row_and_marker_revokes_preexisting_binding(
    tmp_path: Path,
) -> None:
    app1 = create_app(_settings(tmp_path))
    with TestClient(app1) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token, binding_id = mint_binding_token(app1, profile_id=profile_id)
        with app1.state.session_factory() as session:
            row = session.get(McpEpoch, "current")
            assert row is not None
            session.delete(row)
            session.commit()
        marker_path(tmp_path).unlink()

    app2 = create_app(_settings(tmp_path))
    with TestClient(app2) as _client:
        pass
    with app2.state.session_factory() as session:
        epoch_row = session.get(McpEpoch, "current")
        assert epoch_row is not None and epoch_row.epoch == 2
        binding = session.get(McpBinding, binding_id)
        assert binding is not None and binding.revoked_at is not None
        try:
            binding_service.verify_binding_token(session, token)
            raise AssertionError("missing-epoch initialization must revoke old bindings")
        except binding_service.McpError as error:
            assert error.code == "unauthorized"


def test_backup_restore_recovery_failure_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token, binding_id = mint_binding_token(app, profile_id=profile_id)
        old_cookie = client.headers["Cookie"]
        old_epoch = app.state.mcp_epoch.epoch
        from app.domain.models import Exercise, Note, StudyProposal
        from app.services.mcp import service as mcp_service

        course_id = str(
            client.post("/api/v1/courses", json={"title": "Restore proposal gate"}).json()["id"]
        )
        evidence_id = str(
            client.post(
                "/api/v1/evidence",
                json={"text": "Restore gate evidence", "label": "Restore"},
            ).json()["id"]
        )
        propose_token, _propose_binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.propose"],
            client_id="restore-proposal",
        )
        proposed = mcp_service.execute_bound_tool(
            app.state.session_factory,
            propose_token,
            "study_propose_note",
            {
                "course_id": course_id,
                "title": "Restore gated note",
                "body_md": "Must not be approved while store is not ready.",
                "evidence_ids": [evidence_id],
                "client_operation_id": "op-restore-gated",
            },
        )
        assert "error" not in proposed, proposed
        proposal_id = str(proposed["proposal_id"])
        package = build_backup(app.state.settings.db_path, app.state.blobs)

        def _fail_recovery(*args: Any, **kwargs: Any) -> Any:
            raise McpStoreUnavailable("recovery injected failure")

        monkeypatch.setattr("app.services.mcp.bindings.recover_after_restore", _fail_recovery)
        failed = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert failed.status_code == 503, failed.text
        assert failed.json()["detail"]["code"] == "mcp_restore_unavailable"
        assert app.state.mcp_store_ready is False
        assert not marker_path(tmp_path).exists()
        assert app.state.auth.machine_verifier(None, token) is None
        # Every management route is gated fail-closed while recovery failed.
        assert client.get("/api/v1/me/mcp-clients").status_code == 503
        assert client.get("/api/v1/me/mcp-clients/audit").status_code == 503
        assert (
            client.post(
                "/api/v1/me/mcp-clients/pair",
                json={
                    "client_id": "after-failed-restore",
                    "client_kind": "harness",
                    "scopes": ["study.read"],
                },
            ).status_code
            == 503
        )
        assert client.post(f"/api/v1/me/mcp-clients/{binding_id}/rotate").status_code == 503
        assert client.post(f"/api/v1/me/mcp-clients/{binding_id}/revoke").status_code == 503
        assert client.get("/api/v1/proposals").status_code == 503
        assert client.get(f"/api/v1/proposals/{proposal_id}").status_code == 503
        assert client.post(f"/api/v1/proposals/{proposal_id}/approve").status_code == 503
        assert client.post(f"/api/v1/proposals/{proposal_id}/reject").status_code == 503
        with app.state.session_factory() as session:
            proposal = session.get(StudyProposal, proposal_id)
            assert proposal is not None
            assert proposal.status == "pending" and proposal.result_id is None
            assert list(session.scalars(select(Note))) == []
            assert list(session.scalars(select(Exercise))) == []
        loopback = AnonymousTestClient(
            app,
            base_url="http://127.0.0.1:8200",
            headers={
                "Host": "127.0.0.1:8200",
                "Origin": "http://127.0.0.1:8200",
            },
            client=("127.0.0.1", 50000),
        )
        exchange = loopback.post(
            "/api/v1/me/mcp-clients/exchange",
            json={
                "code": "any-code",
                "client_id": "after-failed-restore",
                "client_kind": "harness",
            },
        )
        assert exchange.status_code == 503, exchange.text

    # Restart without an on-disk marker forces a restore bump/revocation
    # before serving; old MCP token and old web session are both rejected.
    restarted = create_app(_settings(tmp_path))
    with TestClient(restarted) as _client:
        pass
    assert restarted.state.mcp_store_ready is True
    assert restarted.state.mcp_epoch.epoch > old_epoch
    assert restarted.state.auth.machine_verifier(None, token) is None
    old_session_client = AnonymousTestClient(restarted, headers={"Cookie": old_cookie})
    assert old_session_client.get("/api/v1/auth/me").status_code == 401
    with restarted.state.session_factory() as session:
        binding = session.get(McpBinding, binding_id)
        assert binding is not None and binding.revoked_at is not None
        proposal = session.get(StudyProposal, proposal_id)
        assert proposal is not None
        assert proposal.status == "expired"
        assert proposal.stale_reason == "binding_epoch_changed"
        assert proposal.result_id is None
        try:
            binding_service.verify_binding_token(session, token)
            raise AssertionError("old token must stay rejected after failed-restore restart")
        except binding_service.McpError as error:
            assert error.code == "unauthorized"


def test_recover_after_restore_force_bumps(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token, _binding_id = mint_binding_token(app, profile_id=profile_id)
        result = recover_after_restore(
            app.state.session_factory,
            data_dir=tmp_path,
            manage_stage_flag=True,
            stage_flag_callback=_stage_callback,
        )
        assert result.bumped is True
        with app.state.session_factory() as session:
            try:
                binding_service.verify_binding_token(session, token)
                raise AssertionError("binding must be rejected after forced restore bump")
            except binding_service.McpError as error:
                assert error.code == "unauthorized"


def test_recover_after_restore_now_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixed_now = datetime(2026, 12, 20, 12, 34, 56, tzinfo=UTC)
    captured: dict[str, Any] = {}

    def fake_ensure(*args: Any, **kwargs: Any) -> Any:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return binding_service.EpochReady(epoch=2, bumped=True)

    monkeypatch.setattr(binding_service, "ensure_epoch_ready", fake_ensure)
    result = recover_after_restore(
        lambda: None,  # type: ignore[arg-type]
        data_dir=tmp_path,
        now=fixed_now,
        manage_stage_flag=True,
        stage_flag_callback=_stage_callback,
        snapshot_setter=lambda snapshot: captured.setdefault("snapshot", snapshot),
    )
    assert result.bumped is True
    assert captured["kwargs"]["now"] == fixed_now
    assert captured["kwargs"]["manage_stage_flag"] is True
    assert captured["kwargs"]["force_restore_bump"] is True
    assert captured["kwargs"]["initialize_if_missing"] is True
    assert captured["kwargs"]["data_dir"] == tmp_path
    assert captured["kwargs"]["stage_flag_callback"] is _stage_callback
