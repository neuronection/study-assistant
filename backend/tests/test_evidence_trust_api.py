"""PostgreSQL approval-token sentinel twin (plan 116 H2-A).

Skipped unless ``SA_TEST_DATABASE_URL`` points at a disposable PostgreSQL
server. A scratch database is created, migrated to head, exercised through a
real preview request, and dropped again. The scan asserts the synthetic
approval-token sentinel is absent from decoded ``pg_restore`` output of the
backup archive's ``database.dump`` and application logs, with a synthetic
positive-control row proving the decoded dump scan sees table data. It does
not claim coverage of PostgreSQL on-disk data/WAL internals, OS/access logs,
swap/core dumps, Desktop ``.bak`` files, browser storage, external copies,
screenshots, or clipboard.
"""

from __future__ import annotations

import io
import logging
import os
import socket
import subprocess
import tempfile
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from filelock import FileLock
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.pool import NullPool
from test_chat_api import NoDescriber, NoEmbedder, ScriptedGateway

from alembic import command
from app.ai.types import ResolvedModel
from app.core.config import Settings
from app.main import create_app
from app.services.platform.backup import pg_connection

# gate-allow: DATABASE_URL (module local; the env read is SA_TEST_DATABASE_URL)
DATABASE_URL = os.environ.get("SA_TEST_DATABASE_URL", "")

if not DATABASE_URL:
    pytest.skip(
        "SA_TEST_DATABASE_URL is not set — the PostgreSQL sentinel twin needs a disposable server",
        allow_module_level=True,
    )

_MIGRATION_LOCK = FileLock(os.path.join(tempfile.gettempdir(), "sa-trust-pg-migrations.lock"))


@pytest.fixture(scope="module", autouse=True)
def _loopback_sockets() -> Iterator[None]:
    """Restore real sockets for the loopback PG connection; re-arm the guard after."""
    saved: dict[str, Any] = {
        name: socket.socket.__dict__.get(name) for name in ("connect", "connect_ex")
    }
    for name, original in saved.items():
        if original is not None:
            delattr(socket.socket, name)
    try:
        yield
    finally:
        for name, original in saved.items():
            if original is not None:
                setattr(socket.socket, name, original)


@pytest.fixture(scope="module")
def migrated_pg(_loopback_sockets: None) -> Iterator[tuple[Engine, str]]:
    """A scratch database on the configured server, migrated to head."""
    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_trustsentinel_{uuid.uuid4().hex[:8]}"
    scratch_url = base.set(database=scratch)
    maintenance = create_engine(base.set(database="postgres"), poolclass=NullPool)
    engine = create_engine(scratch_url, poolclass=NullPool)
    try:
        with _MIGRATION_LOCK:
            with maintenance.connect() as conn:
                conn.execution_options(isolation_level="AUTOCOMMIT")
                conn.execute(text(f'CREATE DATABASE "{scratch}"'))
            alembic_cfg = Config("alembic.ini")
            alembic_cfg.set_main_option(
                "sqlalchemy.url", scratch_url.render_as_string(hide_password=False)
            )
            command.upgrade(alembic_cfg, "head")
        yield engine, scratch_url.render_as_string(hide_password=False)
    finally:
        engine.dispose()
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
        maintenance.dispose()


class _PgSentinelGateway(ScriptedGateway):
    def resolve_chain(
        self, task: str, course_id: str | None = None, *, owner_user_id: str | None = None
    ) -> list[ResolvedModel]:
        return [self.resolve(task, course_id)]


def _decode_pg_dump(dump: bytes, database_url: str) -> str:
    """Plain-SQL output of a custom-format dump via ``pg_restore``.

    The archive member is ``pg_dump -Fc`` and compresses table data, so a raw
    byte scan cannot see row values. Decode it through the same ``pg_restore``
    client/toolchain used by restore before searching for secrets.
    """
    _args, env = pg_connection(database_url)
    result = subprocess.run(
        ["pg_restore", "--no-owner", "--no-privileges", "-f", "-"],
        input=dump,
        capture_output=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return result.stdout.decode("utf-8")


def test_approval_token_sentinel_scan_postgres_dump(
    migrated_pg: tuple[Engine, str],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    engine, database_url = migrated_pg
    settings = Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
        database_url=database_url,
    )
    app = create_app(
        settings,
        gateway=_PgSentinelGateway([]),
        embedder=NoEmbedder(),  # type: ignore[arg-type]
        describer=NoDescriber(),  # type: ignore[arg-type]
    )
    sentinel = "SYNTHETIC-PG-APPROVAL-SENTINEL-XYZ"
    control = "SYNTHETIC-PG-POSITIVE-CONTROL-9F3A"
    with TestClient(app) as client:
        session = client.post("/api/v1/chat/sessions", json={}).json()
        preview = client.post(
            "/api/v1/evidence/preview",
            json={
                "chat_session_id": session["id"],
                "mode": "fresh",
                "intent": "ask",
                "input": {"kind": "text", "text": sentinel, "label": sentinel},
                "retention": "excerpt",
            },
        )
        assert preview.status_code == 200, preview.text
        token = preview.json()["approval_token"]
        assert token
        assert sentinel not in caplog.text
        assert token not in caplog.text
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, full_name, is_active, is_admin, "
                    "failed_login_attempts, token_version, created_at, updated_at) "
                    "VALUES (:id, :email, :full_name, true, false, 0, 1, now(), now())"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "email": f"{uuid.uuid4().hex}@control.test",
                    "full_name": control,
                },
            )
        exported = client.get("/api/v1/backup/export")
        assert exported.status_code == 200, exported.text
        package = exported.content
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            names = archive.namelist()
            assert "database.dump" in names
            dump_member = archive.read("database.dump")
            for member in names:
                if member == "database.dump":
                    continue
                member_bytes = archive.read(member)
                for value in (sentinel, token):
                    assert value.encode("utf-8") not in member_bytes
                    assert value.encode("utf-32-le") not in member_bytes
        decoded_dump = _decode_pg_dump(dump_member, database_url)
        assert control in decoded_dump
        assert sentinel not in decoded_dump
        assert token not in decoded_dump
        assert sentinel not in caplog.text
        assert token not in caplog.text
        restored = client.post(
            "/api/v1/backup/restore",
            files={"file": ("backup.zip", package, "application/zip")},
        )
        assert restored.status_code == 200, restored.text
        assert sentinel not in caplog.text
        assert token not in caplog.text
    assert sentinel not in caplog.text
    assert token not in caplog.text
