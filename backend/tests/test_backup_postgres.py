"""PostgreSQL twins for backup/restore and checkpointer pruning (ADR-0022 S3).

Skipped unless ``SA_TEST_DATABASE_URL`` points at a disposable PostgreSQL
server. Scratch databases are created on that server, exercised, and dropped
again — the caller's database is never touched.
"""

import json
import os
import socket
import time
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from alembic import command
from app.ai.graphs.checkpointer import prune_checkpoints
from app.api.backup import apply_restore
from app.core import config as app_config
from app.core import secrets as secret_store
from app.core.config import Settings
from app.domain.models import OperationLedger, Profile, Provider, StudyEvidence, User
from app.services.platform import evidence as evidence_service
from app.services.platform.backup import (
    DB_KIND_POSTGRES,
    DB_NAME,
    DB_NAME_PG,
    MANIFEST_NAME,
    DatabaseDump,
    build_backup,
    database_is_healthy,
    read_archive,
    restore_database_pg,
)
from app.services.platform.evidence import (
    EvidenceUnavailable,
    create_paste_evidence,
    purge_expired_operation_ledger,
    verify_quote_text,
    verify_request_mac,
)

# gate-allow: DATABASE_URL (module local; the env read is SA_TEST_DATABASE_URL)
DATABASE_URL = os.environ.get("SA_TEST_DATABASE_URL", "")

if not DATABASE_URL:
    pytest.skip(
        "SA_TEST_DATABASE_URL is not set — the PostgreSQL backup twins need a disposable server",
        allow_module_level=True,
    )


@pytest.fixture(scope="module", autouse=True)
def _loopback_sockets() -> Iterator[None]:
    """conftest's session-wide network guard shadows ``socket.socket.connect``
    with a deny function; talking to the PostgreSQL server needs the real
    one back. Restore the guard afterwards so other modules keep it."""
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


def _create_database(base: URL, name: str) -> None:
    maintenance = create_engine(base.set(database="postgres"), poolclass=NullPool)
    try:
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        maintenance.dispose()


def _drop_database(base: URL, name: str) -> None:
    maintenance = create_engine(base.set(database="postgres"), poolclass=NullPool)
    try:
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        maintenance.dispose()


def _engine_url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


@pytest.fixture(scope="module")
def migrated_pg(_loopback_sockets: None) -> Iterator[Engine]:
    """A scratch database on the same server, migrated to head."""
    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_baktest_{uuid.uuid4().hex[:8]}"
    _create_database(base, scratch)
    scratch_url = base.set(database=scratch)
    engine: Engine | None = None
    try:
        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option(
            "sqlalchemy.url", scratch_url.render_as_string(hide_password=False)
        )
        command.upgrade(alembic_cfg, "head")
        engine = create_engine(scratch_url, poolclass=NullPool)
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        _drop_database(base, scratch)


@pytest.fixture(scope="module")
def checkpoints_pg(_loopback_sockets: None) -> Iterator[Engine]:
    """A scratch database with the LangGraph checkpoint table shape
    (`checkpoints` / `checkpoint_writes`) created via raw SQL."""
    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_ckpttest_{uuid.uuid4().hex[:8]}"
    _create_database(base, scratch)
    engine = create_engine(base.set(database=scratch), poolclass=NullPool)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE checkpoints ("
                    "thread_id text NOT NULL, "
                    "checkpoint_ns text NOT NULL, "
                    "checkpoint_id text NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE checkpoint_writes ("
                    "thread_id text NOT NULL, "
                    "checkpoint_ns text NOT NULL, "
                    "checkpoint_id text NOT NULL, "
                    "task_id text NOT NULL, "
                    "idx integer NOT NULL)"
                )
            )
        yield engine
    finally:
        engine.dispose()
        _drop_database(base, scratch)


def test_build_backup_uses_pg_dump_member(migrated_pg: Engine, tmp_path: Path) -> None:
    blobs_dir = tmp_path / "blobs"
    blobs_dir.mkdir()
    (blobs_dir / "note.bin").write_bytes(b"blob-bytes")

    package = build_backup(
        tmp_path / "study.sqlite3", blobs_dir, database_url=_engine_url(migrated_pg)
    )

    with zipfile.ZipFile(BytesIO(package)) as archive:
        names = archive.namelist()
    assert MANIFEST_NAME in names
    assert DB_NAME_PG in names
    assert DB_NAME not in names

    database, blobs = read_archive(package)
    assert database.kind == DB_KIND_POSTGRES
    assert blobs == {"note.bin": b"blob-bytes"}
    assert database_is_healthy(database)


def test_pg_dump_restore_round_trip(migrated_pg: Engine, tmp_path: Path) -> None:
    url = _engine_url(migrated_pg)
    seeded = {"aaa@example.org", "bbb@example.org"}
    with migrated_pg.begin() as conn:
        for email in sorted(seeded):
            conn.execute(
                text(
                    "INSERT INTO users (id, email, full_name, is_active, is_admin, "
                    "failed_login_attempts, token_version, created_at, updated_at) "
                    "VALUES (:id, :email, '', true, false, 0, 1, now(), now())"
                ),
                {"id": str(uuid.uuid4()), "email": email},
            )

    package = build_backup(tmp_path / "study.sqlite3", tmp_path / "blobs", database_url=url)
    database, _blobs = read_archive(package)
    assert database.kind == DB_KIND_POSTGRES

    with migrated_pg.begin() as conn:
        conn.execute(text("DELETE FROM users"))
        remaining = conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
    assert remaining == 0

    restore_database_pg(url, database.data)

    with migrated_pg.connect() as conn:
        emails = {row[0] for row in conn.execute(text("SELECT email FROM users")).fetchall()}
    assert emails == seeded


def test_garbage_pg_dump_is_not_healthy() -> None:
    assert database_is_healthy(DatabaseDump(DB_KIND_POSTGRES, b"garbage")) is False

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(MANIFEST_NAME, json.dumps({"format": "sa-backup/v1"}))
        archive.writestr(DB_NAME_PG, b"garbage")
    database, _blobs = read_archive(buffer.getvalue())
    assert database.kind == DB_KIND_POSTGRES
    assert database_is_healthy(database) is False


def test_prune_checkpoints_engine_removes_stale_threads(
    checkpoints_pg: Engine,
) -> None:
    stale_id = str(uuid.UUID(int=0))  # hex prefix far below any recent cutoff
    fresh_id = str(uuid.UUID(int=(1 << 128) - 1))  # far above it
    with checkpoints_pg.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id) "
                "VALUES ('t-stale', '', :cid)"
            ),
            {"cid": stale_id},
        )
        conn.execute(
            text(
                "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id) "
                "VALUES ('t-fresh', '', :cid)"
            ),
            {"cid": fresh_id},
        )
        conn.execute(
            text(
                "INSERT INTO checkpoint_writes (thread_id, checkpoint_ns, "
                "checkpoint_id, task_id, idx) "
                "VALUES ('t-stale', '', :cid, 'task-1', 0)"
            ),
            {"cid": stale_id},
        )
        conn.execute(
            text(
                "INSERT INTO checkpoint_writes (thread_id, checkpoint_ns, "
                "checkpoint_id, task_id, idx) "
                "VALUES ('t-fresh', '', :cid, 'task-1', 0)"
            ),
            {"cid": fresh_id},
        )
        conn.execute(
            text(
                "INSERT INTO checkpoint_writes (thread_id, checkpoint_ns, "
                "checkpoint_id, task_id, idx) "
                "VALUES ('t-fresh', '', 'orphan-checkpoint', 'task-2', 0)"
            )
        )

    deleted = prune_checkpoints(
        Path("unused-sqlite-path"),
        ttl_days=14,
        now_ms=int(time.time() * 1000),
        engine=checkpoints_pg,
    )
    assert deleted == 1

    with checkpoints_pg.connect() as conn:
        checkpoints = {
            (row[0], row[2])
            for row in conn.execute(
                text("SELECT thread_id, checkpoint_ns, checkpoint_id FROM checkpoints")
            ).fetchall()
        }
        writes = {
            (row[0], row[2], row[3])
            for row in conn.execute(
                text(
                    "SELECT thread_id, checkpoint_ns, checkpoint_id, task_id FROM checkpoint_writes"
                )
            ).fetchall()
        }
    assert checkpoints == {("t-fresh", fresh_id)}
    # stale thread's write row and the orphaned write row are both gone
    assert writes == {("t-fresh", fresh_id, "task-1")}

    assert (
        prune_checkpoints(
            Path("unused-sqlite-path"),
            ttl_days=14,
            now_ms=int(time.time() * 1000),
            engine=checkpoints_pg,
        )
        == 0
    )


def test_operation_ledger_backup_restore_expiry_semantics_postgres(tmp_path: Path) -> None:
    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_bakledger_{uuid.uuid4().hex[:8]}"
    _create_database(base, scratch)
    scratch_url = base.set(database=scratch)
    engine: Engine | None = None
    try:
        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option(
            "sqlalchemy.url", scratch_url.render_as_string(hide_password=False)
        )
        command.upgrade(alembic_cfg, "head")
        engine = create_engine(scratch_url, poolclass=NullPool)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            user = User(
                email=f"pg-backup-ledger-{uuid.uuid4().hex[:8]}@test.local",
                password_hash=None,
            )
            session.add(user)
            session.flush()
            profile = Profile(user_id=user.id, name="Default", is_default=True)
            session.add(profile)
            session.flush()
            evidence = StudyEvidence(
                profile_id=profile.id,
                evidence_kind="paste",
                safe_label="PG backup expiry",
                retention="excerpt",
                quote="kept",
                locator_schema_version=1,
                created_via="study_ui",
            )
            session.add(evidence)
            session.flush()
            session.add(
                OperationLedger(
                    profile_id=profile.id,
                    action="evidence.create",
                    client_operation_id="pg-backup-expiry-op",
                    request_digest="0" * 64,
                    request_mac_version="v1",
                    status="completed",
                    result_kind="evidence",
                    result_id=evidence.id,
                    expires_at=datetime.now(UTC) - timedelta(days=1),
                )
            )
            session.commit()
            evidence_id = evidence.id
        blobs_dir = tmp_path / "blobs"
        blobs_dir.mkdir()
        url = engine.url.render_as_string(hide_password=False)
        package = build_backup(tmp_path / "unused.sqlite3", blobs_dir, database_url=url)
        database, _blobs = read_archive(package)
        assert database.kind == DB_KIND_POSTGRES
        with factory() as session:
            session.execute(delete(OperationLedger))
            session.execute(delete(StudyEvidence))
            session.commit()
        restore_database_pg(url, database.data)
        with factory() as session:
            ledger = session.scalar(select(OperationLedger))
            assert ledger is not None
            assert ledger.expires_at is not None
            assert session.get(StudyEvidence, evidence_id) is not None
            assert purge_expired_operation_ledger(session) == 1
            session.commit()
            assert session.scalar(select(OperationLedger)) is None
    finally:
        if engine is not None:
            engine.dispose()
        _drop_database(base, scratch)


_MAC_SLOT_REFS = (
    "evidence:request-mac:v1",
    "evidence:request-mac:v2",
    "evidence:quote-mac:v1",
    "evidence:quote-mac:v2",
)


def _capture_mac_slots() -> dict[str, str | None]:
    return {ref: secret_store.get_secret(ref) for ref in _MAC_SLOT_REFS}


def _restore_mac_slots(originals: dict[str, str | None]) -> None:
    for ref, original in originals.items():
        if original is None:
            with suppress(Exception):
                secret_store.delete_secret(ref)
        else:
            secret_store.set_secret(ref, original)


def _rotate_mac_config_backup(
    monkeypatch: pytest.MonkeyPatch, *, active: str, previous: str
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


def test_mac_ring_previous_version_replay_after_backup_restore_postgres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    originals = _capture_mac_slots()
    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_bakmac_{uuid.uuid4().hex[:8]}"
    _create_database(base, scratch)
    scratch_url = base.set(database=scratch)
    engine: Engine | None = None
    try:
        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option(
            "sqlalchemy.url", scratch_url.render_as_string(hide_password=False)
        )
        command.upgrade(alembic_cfg, "head")
        engine = create_engine(scratch_url, poolclass=NullPool)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        text_value = "PG backup restore MAC replay quote"
        label = "PG backup MAC replay"
        client_operation_id = "pg-backup-mac-replay-op"
        with factory() as session:
            user = User(
                email=f"pg-bakmac-{uuid.uuid4().hex[:8]}@test.local",
                password_hash=None,
            )
            session.add(user)
            session.flush()
            profile = Profile(user_id=user.id, name="Default", is_default=True)
            session.add(profile)
            session.flush()
            evidence = create_paste_evidence(
                session,
                profile_id=profile.id,
                text=text_value,
                label=label,
                client_operation_id=client_operation_id,
            )
            session.commit()
            profile_id = profile.id
            evidence_id = evidence.id
            quote = evidence.quote or ""
            quote_mac = evidence.quote_mac
            assert quote_mac is not None
            assert evidence.mac_key_version == "v1"
        blobs_dir = tmp_path / "blobs"
        blobs_dir.mkdir()
        url = engine.url.render_as_string(hide_password=False)
        package = build_backup(tmp_path / "unused.sqlite3", blobs_dir, database_url=url)
        database, _blobs = read_archive(package)
        assert database.kind == DB_KIND_POSTGRES
        with factory() as session:
            session.execute(delete(OperationLedger))
            session.execute(delete(StudyEvidence))
            session.commit()
        restore_database_pg(url, database.data)
        with factory() as session:
            ledger = session.scalar(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == client_operation_id
                )
            )
            assert ledger is not None
            assert ledger.result_id == evidence_id
            assert ledger.request_mac_version == "v1"
            restored = session.get(StudyEvidence, evidence_id)
            assert restored is not None
            assert restored.quote_mac == quote_mac
            assert restored.mac_key_version == "v1"
        _rotate_mac_config_backup(monkeypatch, active="v2", previous="v1")
        assert secret_store.get_secret("evidence:request-mac:v2") is None
        assert secret_store.get_secret("evidence:quote-mac:v2") is None
        with factory() as session:
            replay = create_paste_evidence(
                session,
                profile_id=profile_id,
                text=text_value,
                label=label,
                client_operation_id=client_operation_id,
            )
            session.commit()
            assert replay.id == evidence_id
        with factory() as session:
            ledgers = list(session.scalars(select(OperationLedger)))
            assert len(ledgers) == 1
            ledger = ledgers[0]
            assert ledger.result_id == evidence_id
            assert ledger.request_mac_version == "v1"
            rows = list(session.scalars(select(StudyEvidence)))
            assert [row.id for row in rows] == [evidence_id]
            restored = rows[0]
            assert restored.quote_mac == quote_mac
            assert restored.mac_key_version == "v1"
            assert verify_quote_text(quote, restored.quote_mac or "", "v1") is True
            assert verify_quote_text(quote, quote_mac, "v9") is False
            assert verify_quote_text(quote, "0" * 64, "v1") is False
        with pytest.raises(EvidenceUnavailable):
            verify_request_mac(b"{}", "0" * 64, "v9")
        assert secret_store.get_secret("evidence:request-mac:v2") is None
        assert secret_store.get_secret("evidence:quote-mac:v2") is None
    finally:
        _restore_mac_slots(originals)
        if engine is not None:
            engine.dispose()
        _drop_database(base, scratch)


def test_source_tables_anchor_mac_and_evidence_pins_backup_restore_postgres(
    tmp_path: Path,
) -> None:
    from app.domain.models import (
        Course,
        DocumentAnchor,
        Material,
        SourceRevision,
        SourceUnit,
    )
    from app.services.platform.evidence import quote_mac_for_text

    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_baksrc_{uuid.uuid4().hex[:8]}"
    _create_database(base, scratch)
    scratch_url = base.set(database=scratch)
    engine: Engine | None = None
    try:
        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option(
            "sqlalchemy.url", scratch_url.render_as_string(hide_password=False)
        )
        command.upgrade(alembic_cfg, "head")
        engine = create_engine(scratch_url, poolclass=NullPool)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        quote = "print('pg-source-backup')"
        quote_mac, mac_version = quote_mac_for_text(quote)
        unit_text = "print('pg-source-backup')\n"
        with factory() as session:
            user = User(
                email=f"pg-baksrc-{uuid.uuid4().hex[:8]}@test.local",
                password_hash=None,
            )
            session.add(user)
            session.flush()
            profile = Profile(user_id=user.id, name="Default", is_default=True)
            session.add(profile)
            session.flush()
            course = Course(profile_id=profile.id, title="PG source backup")
            session.add(course)
            session.flush()
            material = Material(
                profile_id=profile.id,
                course_id=course.id,
                kind="code",
                title="PG source",
                filename="pg.py",
                status="ready",
            )
            session.add(material)
            session.flush()
            revision = SourceRevision(
                profile_id=profile.id,
                material_id=material.id,
                revision_key="pg-revision-key",
                format_id="code",
                projector_version="1",
                projection_status="ready",
                truncated=False,
            )
            session.add(revision)
            session.flush()
            encoded = unit_text.encode()
            import hashlib

            session.add(
                SourceUnit(
                    revision_id=revision.id,
                    unit_key="code",
                    profile_id=profile.id,
                    ordinal=0,
                    kind="code",
                    text=unit_text,
                    byte_length=len(encoded),
                    source_digest=hashlib.sha256(encoded).hexdigest(),
                    line_starts=[0, len(encoded)],
                    line_count=2,
                )
            )
            anchor = DocumentAnchor(
                profile_id=profile.id,
                material_id=material.id,
                anchor_kind="code_range",
                quote=quote,
                quote_mac=quote_mac,
                mac_key_version=mac_version,
                payload={
                    "coordinate_space": "source",
                    "format_id": "code",
                    "revision_id": str(revision.id),
                    "revision_key": "pg-revision-key",
                    "unit_key": "code",
                    "unit_kind": "code",
                    "source_digest": hashlib.sha256(encoded).hexdigest(),
                    "start_byte": 0,
                    "end_byte": len(quote.encode()),
                    "start_utf16": 0,
                    "end_utf16": len(quote),
                    "line_start": 1,
                    "line_end": 2,
                    "column_start": 0,
                    "column_end": len(quote),
                },
                color="yellow",
                source="user",
            )
            session.add(anchor)
            session.flush()
            evidence = StudyEvidence(
                profile_id=profile.id,
                material_id=material.id,
                revision_id=revision.id,
                anchor_id=anchor.id,
                evidence_kind="material",
                format_id="code",
                safe_label="pg.py:1",
                retention="excerpt",
                quote=quote,
                quote_mac=quote_mac,
                mac_key_version=mac_version,
                locator_schema_version=2,
                locator=anchor.payload,
                verification_state="exact",
                created_via="study_ui",
            )
            session.add(evidence)
            session.commit()
            revision_id = revision.id
            anchor_id = anchor.id
            evidence_id = evidence.id
        blobs_dir = tmp_path / "blobs"
        blobs_dir.mkdir()
        url = engine.url.render_as_string(hide_password=False)
        package = build_backup(tmp_path / "unused.sqlite3", blobs_dir, database_url=url)
        database, _blobs = read_archive(package)
        assert database.kind == DB_KIND_POSTGRES
        with factory() as session:
            session.execute(delete(StudyEvidence))
            session.execute(delete(DocumentAnchor))
            session.execute(delete(SourceUnit))
            session.execute(delete(SourceRevision))
            session.commit()
        restore_database_pg(url, database.data)
        with factory() as session:
            restored_revision = session.get(SourceRevision, revision_id)
            assert restored_revision is not None
            restored_unit = session.scalar(select(SourceUnit))
            assert restored_unit is not None and restored_unit.text == unit_text
            restored_anchor = session.get(DocumentAnchor, anchor_id)
            assert restored_anchor is not None
            assert restored_anchor.quote_mac == quote_mac
            assert restored_anchor.mac_key_version == mac_version
            restored_evidence = session.get(StudyEvidence, evidence_id)
            assert restored_evidence is not None
            assert restored_evidence.revision_id == revision_id
            assert restored_evidence.anchor_id == anchor_id
            assert restored_evidence.quote_mac == quote_mac
            assert restored_evidence.locator_schema_version == 2
            assert verify_quote_text(
                restored_evidence.quote or "",
                restored_evidence.quote_mac or "",
                restored_evidence.mac_key_version or "",
            )
    finally:
        if engine is not None:
            engine.dispose()
        _drop_database(base, scratch)


@pytest.mark.parametrize("mode", ["missing", "forged", "dml_role"])
def test_restore_validates_provider_refs_before_pg_swap(tmp_path: Path, mode: str) -> None:
    """Invalid refs fail closed on a DML-only role; valid restore requires DDL."""
    base = make_url(DATABASE_URL)
    archive_name = f"{base.database or 'postgres'}_arch_{uuid.uuid4().hex[:8]}"
    live_name = f"{base.database or 'postgres'}_live_{uuid.uuid4().hex[:8]}"
    _create_database(base, archive_name)
    _create_database(base, live_name)
    try:
        archive_url = base.set(database=archive_name)
        live_url = base.set(database=live_name)
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", archive_url.render_as_string(hide_password=False))
        command.upgrade(cfg, "head")
        cfg.set_main_option("sqlalchemy.url", live_url.render_as_string(hide_password=False))
        command.upgrade(cfg, "head")

        archive_engine = create_engine(archive_url, poolclass=NullPool)
        live_engine = create_engine(live_url, poolclass=NullPool)
        app_role = f"sa_dml_{uuid.uuid4().hex[:8]}"
        with live_engine.begin() as conn:
            conn.execute(
                text(
                    f"CREATE ROLE \"{app_role}\" LOGIN PASSWORD 'dml-only-pw' "
                    "NOCREATEDB NOSUPERUSER"
                )
            )
        try:
            archive_factory = sessionmaker(bind=archive_engine, expire_on_commit=False)
            with archive_factory() as session:
                user = User(email=f"pg-archive-{mode}@test.local", password_hash=None)
                session.add(user)
                session.flush()
                provider = Provider(
                    name=f"Archive {mode} provider",
                    type="openai_compatible",
                    base_url="https://api.example.test/v1",
                    keyring_ref="pending",
                    scope="user",
                    user_id=user.id,
                    enabled=True,
                    is_local=mode == "dml_role",
                )
                session.add(provider)
                session.flush()
                if mode == "missing":
                    provider.keyring_ref = f"user:{user.id}:provider:{provider.id}"
                elif mode == "forged":
                    provider.keyring_ref = f"user:{uuid.uuid4()}:provider:{provider.id}"
                else:
                    provider.keyring_ref = f"user:{user.id}:provider:{provider.id}"
                session.commit()
                archive_provider_id = provider.id

            live_factory = sessionmaker(bind=live_engine, expire_on_commit=False)
            with live_factory() as session:
                sentinel = Provider(
                    name="Live sentinel",
                    type="openai_compatible",
                    base_url="https://live.example.test/v1",
                    keyring_ref="pending",
                    scope="system",
                    user_id=None,
                    enabled=True,
                )
                session.add(sentinel)
                session.flush()
                sentinel.keyring_ref = f"provider:{sentinel.id}"
                session.commit()
                sentinel_id = sentinel.id

            blobs_dir = tmp_path / "blobs"
            blobs_dir.mkdir()
            package = build_backup(
                tmp_path / "unused.sqlite3",
                blobs_dir,
                database_url=archive_url.render_as_string(hide_password=False),
            )
            app_url = live_url.set(username=app_role, password="dml-only-pw").render_as_string(
                hide_password=False
            )
            request = SimpleNamespace(
                app=SimpleNamespace(
                    state=SimpleNamespace(
                        settings=Settings(
                            data_dir=tmp_path,
                            database_url=app_url,
                        ),
                        blobs=SimpleNamespace(local_root=lambda: blobs_dir),
                        evidence_approvals=None,
                        mcp_store_ready=True,
                    )
                )
            )
            with pytest.raises(HTTPException) as raised:
                apply_restore(request, package)  # type: ignore[arg-type]
            if mode == "dml_role":
                assert raised.value.status_code == 503
                assert "privilege" in str(raised.value.detail).lower()
            else:
                assert raised.value.status_code == 422
                assert "credential" in str(raised.value.detail).lower() or (
                    "provider" in str(raised.value.detail).lower()
                )
            with live_factory() as session:
                assert session.get(Provider, sentinel_id) is not None
                assert session.get(Provider, archive_provider_id) is None
                assert session.scalars(select(Provider)).all()[0].name == "Live sentinel"
        finally:
            archive_engine.dispose()
            with live_engine.begin() as conn:
                conn.execute(text(f'DROP ROLE IF EXISTS "{app_role}"'))
            live_engine.dispose()
    finally:
        _drop_database(base, archive_name)
        _drop_database(base, live_name)
