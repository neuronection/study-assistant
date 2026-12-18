"""MCP epoch/restore-marker fail-closed and backup-restore tests (plan 258 T3.1)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from alembic.config import Config
from conftest import mint_binding_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from alembic import command
from app.core.config import Settings
from app.domain.models import (
    McpBinding,
    McpEpoch,
    McpPairingCode,
    McpReplay,
    McpRevocation,
    Profile,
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
from app.services.platform.backup import build_backup


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
    )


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
    )
    assert result.bumped is True
    assert result.epoch == old_epoch + 1
    with app.state.session_factory() as session:
        assert session.get(McpEpoch, "current").epoch == old_epoch + 1
        binding = session.get(McpBinding, binding_id)
        assert binding is not None and binding.revoked_at is not None
        assert list(session.scalars(select(McpReplay))) == []
        assert list(session.scalars(select(McpPairingCode))) == []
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
            before_epoch = session.get(McpEpoch, "current").epoch

        restored = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", backup_bytes, "application/zip")},
        )
        assert restored.status_code == 200, restored.text

        with app.state.session_factory() as session:
            epoch_row = session.get(McpEpoch, "current")
            assert epoch_row is not None
            assert epoch_row.epoch > before_epoch
            restored_a = session.get(McpBinding, binding_a)
            assert restored_a is not None and restored_a.revoked_at is not None
            assert session.get(McpBinding, binding_b) is None
            assert list(session.scalars(select(McpReplay))) == []
            assert list(session.scalars(select(McpPairingCode))) == []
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
    assert "binding rejected" in result.stderr
    assert token not in result.stderr

    new_app = create_app(_settings(tmp_path))
    with TestClient(new_app):
        pass
    with new_app.state.session_factory() as session:
        epoch_row = session.get(McpEpoch, "current")
        assert epoch_row is not None and epoch_row.epoch == 2
        binding = session.get(McpBinding, binding_id)
        assert binding is not None and binding.revoked_at is not None


def test_recover_after_restore_force_bumps(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        token, _binding_id = mint_binding_token(app, profile_id=profile_id)
        result = recover_after_restore(app.state.session_factory, data_dir=tmp_path)
        assert result.bumped is True
        with app.state.session_factory() as session:
            try:
                binding_service.verify_binding_token(session, token)
                raise AssertionError("binding must be rejected after forced restore bump")
            except binding_service.McpError as error:
                assert error.code == "unauthorized"
