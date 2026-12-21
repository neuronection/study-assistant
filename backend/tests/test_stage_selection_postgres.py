"""PostgreSQL-gated twins for stage selection receipts/claim/consume/restore.

Skipped unless ``SA_TEST_DATABASE_URL`` points at a disposable PostgreSQL
server. Scratch databases are created on that server, exercised, and dropped
again — the caller's database is never touched. A local skip is not a
PostgreSQL pass; CI ``postgres-gated`` must run these.
"""

from __future__ import annotations

import os
import socket
import subprocess
import threading
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from test_stage_selection import _stage_arguments

from alembic import command
from app.domain.models import (
    AuditEvent,
    ContextReceipt,
    InstanceSetting,
    McpBinding,
    McpEpoch,
    McpGrant,
    Profile,
    StudyEvidence,
    User,
)
from app.services.mcp import bindings as binding_service
from app.services.mcp.bindings import McpAuthError, recover_after_restore
from app.services.mcp.stage_flag import (
    FLAG_KEY,
    ensure_stage_flag_schema,
    force_stage_flag_off,
    read_live_stage_flag_snapshot,
)
from app.services.platform.backup import DB_NAME_PG, build_backup
from app.services.platform.evidence import STAGE_SESSION_FAMILY_DOMAIN
from app.services.study import stage_selection
from app.services.study.stage_selection import SessionIdentity
from app.services.study.stage_selection_store import StageSelectionStore

PG_TEST_URL = os.environ.get("SA_TEST_DATABASE_URL", "")

if not PG_TEST_URL:
    pytest.skip(
        "SA_TEST_DATABASE_URL is not set — the PostgreSQL stage twins need a disposable server",
        allow_module_level=True,
    )


@pytest.fixture(scope="module", autouse=True)
def _loopback_sockets() -> Iterator[None]:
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


@pytest.fixture()
def pg_engine(_loopback_sockets: None) -> Iterator[Engine]:
    base = make_url(PG_TEST_URL)
    scratch = f"{base.database or 'postgres'}_stagetest_{uuid.uuid4().hex[:8]}"
    _create_database(base, scratch)
    scratch_url = base.set(database=scratch)
    engine: Engine | None = None
    try:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", scratch_url.render_as_string(hide_password=False))
        command.upgrade(cfg, "head")
        engine = create_engine(scratch_url, poolclass=NullPool)
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        _drop_database(base, scratch)


def _seed_pg(
    factory: sessionmaker[Session],
) -> tuple[str, str, str, str, str]:
    now = datetime.now(UTC)
    user_id = str(uuid.uuid4())
    profile_id = str(uuid.uuid4())
    other_profile_id = str(uuid.uuid4())
    other_user_id = str(uuid.uuid4())
    binding_id = str(uuid.uuid4())
    token = uuid.uuid4().hex + uuid.uuid4().hex
    with factory() as session:
        session.add(User(id=user_id, email=f"{user_id[:8]}@pg.local", password_hash=None))
        session.add(
            User(
                id=other_user_id,
                email=f"{other_user_id[:8]}@pg.local",
                password_hash=None,
            )
        )
        session.flush()
        session.add(Profile(id=profile_id, user_id=user_id, name="Default", is_default=True))
        session.add(
            Profile(
                id=other_profile_id,
                user_id=other_user_id,
                name="Default",
                is_default=True,
            )
        )
        session.add(
            McpEpoch(
                key="current",
                epoch=1,
                restore_marker="pg-stage-marker",
                initialized_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            McpBinding(
                id=binding_id,
                user_id=user_id,
                profile_id=profile_id,
                client_id="pg-harness",
                client_kind="harness",
                token_hash=binding_service.sha256_hex(token),
                scopes=["study.stage"],
                expires_at=now + timedelta(days=1),
                epoch=1,
                created_at=now,
                updated_at=now,
            )
        )
        session.flush()
        session.add(
            McpGrant(
                binding_id=binding_id,
                profile_id=profile_id,
                scope="study.stage",
                created_at=now,
            )
        )
        ensure_stage_flag_schema(session)
        session.flush()
        flag = session.get(InstanceSetting, FLAG_KEY)
        if flag is None:
            flag = InstanceSetting(key=FLAG_KEY, value="1", updated_at=now.replace(tzinfo=None))
            session.add(flag)
        else:
            flag.value = "1"
            flag.updated_at = now.replace(tzinfo=None)
        session.commit()
    return user_id, profile_id, other_profile_id, binding_id, token


def _binding_for(session: Session, profile_id: str, token: str) -> binding_service.ResolvedBinding:
    return binding_service.verify_binding_token(
        session,
        token,
        required_scope="study.stage",
        stage_snapshot=read_live_stage_flag_snapshot(session),
    )


def test_pg_composite_fks_receipt_checks_claim_consume_and_pg_dump_sentinel(
    pg_engine: Engine, tmp_path: Path
) -> None:
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    _user_id, profile_id, _other_profile_id, binding_id, token = _seed_pg(factory)
    other_binding_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    with factory() as session:
        # Composite ownership FK rejects cross-profile binding receipts.
        session.add(
            ContextReceipt(
                id=str(uuid.uuid4()),
                profile_id=profile_id,
                binding_id=other_binding_id,
                binding_epoch=1,
                client_id="pg",
                client_kind="harness",
                created_via="external_harness",
                operation_id=str(uuid.uuid4()),
                request_mac="a" * 64,
                request_mac_version="v1",
                status="staged",
                intent="explain",
                selection_kind="text",
                has_question=False,
                byte_size=5,
                created_at=now,
                updated_at=now,
                expires_at=now + timedelta(minutes=10),
                purge_after=now + timedelta(hours=24),
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        # PostgreSQL regex CHECK rejects non-UUIDv4 operation ids.
        for bad in ("not-a-uuid", str(uuid.uuid4()).upper(), str(uuid.uuid1())):
            session.add(
                ContextReceipt(
                    id=str(uuid.uuid4()),
                    profile_id=profile_id,
                    binding_id=binding_id,
                    binding_epoch=1,
                    client_id="pg",
                    client_kind="harness",
                    created_via="external_harness",
                    operation_id=bad,
                    request_mac="a" * 64,
                    request_mac_version="v1",
                    status="staged",
                    intent="explain",
                    selection_kind="text",
                    has_question=False,
                    byte_size=5,
                    created_at=now,
                    updated_at=now,
                    expires_at=now + timedelta(minutes=10),
                    purge_after=now + timedelta(hours=24),
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
    # Stage and consume on PostgreSQL; payload stays in the volatile store.
    store = StageSelectionStore()
    sentinel = "STAGE-SENTINEL-PG-DUMP-0123456789"
    payload_sentinel = "STAGE-SENTINEL-PG-PAYLOAD-0123456789"
    with factory() as session:
        binding = _binding_for(session, profile_id, token)
        staged = stage_selection.execute_stage_selection(
            session,
            binding=binding,
            arguments=_stage_arguments(text=sentinel, question=payload_sentinel),
            stage_store=store,
            snapshot=read_live_stage_flag_snapshot(session),
        )
        session.commit()
        assert staged["status"] == "staged"
        receipt_id = staged["receipt_id"]
    _family = SessionIdentity(
        "family",
        STAGE_SESSION_FAMILY_DOMAIN,
        f"pg-family-{profile_id}",
    )
    with factory() as session:
        stage_selection.claim_receipt(
            session,
            profile_id=profile_id,
            receipt_id=receipt_id,
            claim_nonce="p" * 40,
            identity=_family,
            snapshot=read_live_stage_flag_snapshot(session),
            stage_store=store,
        )
        consumed = stage_selection.consume_receipt(
            session,
            profile_id=profile_id,
            receipt_id=receipt_id,
            claim_nonce="p" * 40,
            retention="excerpt",
            identity=_family,
            snapshot=read_live_stage_flag_snapshot(session),
            stage_store=store,
        )
        assert consumed["status"] == "consumed"
        evidence = session.get(StudyEvidence, consumed["result_evidence_id"])
        assert evidence is not None
        assert evidence.quote == sentinel
        assert evidence.quote_mac is not None
        assert evidence.locator_schema_version == 3
        assert evidence.client_binding_id == binding_id
    # pg_dump sentinel: payload absent from dump; positive control present.
    control = "STAGE-POSITIVE-CONTROL-PG-DUMP"
    with pg_engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS stage_scan_control (marker text)")
        conn.execute(text("DELETE FROM stage_scan_control"))
        conn.execute(
            text("INSERT INTO stage_scan_control (marker) VALUES (:m)"),
            {"m": control},
        )
    blobs_dir = tmp_path / "blobs"
    blobs_dir.mkdir()
    package = build_backup(
        tmp_path / "study.sqlite3",
        blobs_dir,
        database_url=pg_engine.url.render_as_string(hide_password=False),
    )
    with zipfile.ZipFile(BytesIO(package)) as archive:
        dump = archive.read(DB_NAME_PG)
    restored_plain = subprocess.run(
        ["pg_restore", "-f", "-"],
        input=dump,
        capture_output=True,
        check=True,
    ).stdout
    assert control.encode() in restored_plain
    # The staged question payload is volatile-store-only, never in the dump.
    assert payload_sentinel.encode() not in restored_plain
    # The consumed excerpt was explicitly persisted as evidence with its MAC.
    assert sentinel.encode() in restored_plain
    # Stored payload remains in the app store only until cleared.
    assert store.entry_count() == 0


def test_pg_claim_consume_row_lock_cas_concurrency(pg_engine: Engine) -> None:
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    _user_id, profile_id, _other_profile_id, _binding_id, token = _seed_pg(factory)
    store = StageSelectionStore()
    with factory() as session:
        binding = _binding_for(session, profile_id, token)
        staged = stage_selection.execute_stage_selection(
            session,
            binding=binding,
            arguments=_stage_arguments(),
            stage_store=store,
            snapshot=read_live_stage_flag_snapshot(session),
        )
        session.commit()
    receipt_id = staged["receipt_id"]
    identity = SessionIdentity("family", STAGE_SESSION_FAMILY_DOMAIN, f"pg-race-{profile_id}")
    results: list[str] = []

    def worker(index: int) -> None:
        try:
            with factory() as session:
                stage_selection.claim_receipt(
                    session,
                    profile_id=profile_id,
                    receipt_id=receipt_id,
                    claim_nonce=f"{index}" * 40,
                    identity=identity,
                    snapshot=read_live_stage_flag_snapshot(session),
                    stage_store=store,
                )
            results.append("ok")
        except stage_selection.StageActionError as error:
            results.append(error.code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert sorted(results) == ["ok", "receipt_already_claimed"]
    with factory() as session:
        rows = list(session.scalars(select(ContextReceipt).where(ContextReceipt.id == receipt_id)))
        assert len(rows) == 1 and rows[0].status == "claimed"


def test_pg_consume_races_same_and_different_retention(pg_engine: Engine) -> None:
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    _user_id, profile_id, _other_profile_id, _binding_id, token = _seed_pg(factory)
    store = StageSelectionStore()
    identity = SessionIdentity(
        "family", STAGE_SESSION_FAMILY_DOMAIN, f"pg-consume-race-{profile_id}"
    )

    def staged_and_claimed(nonce: str) -> str:
        with factory() as session:
            binding = _binding_for(session, profile_id, token)
            staged = stage_selection.execute_stage_selection(
                session,
                binding=binding,
                arguments=_stage_arguments(),
                stage_store=store,
                snapshot=read_live_stage_flag_snapshot(session),
            )
            session.commit()
        receipt_id = str(staged["receipt_id"])
        with factory() as session:
            stage_selection.claim_receipt(
                session,
                profile_id=profile_id,
                receipt_id=receipt_id,
                claim_nonce=nonce,
                identity=identity,
                snapshot=read_live_stage_flag_snapshot(session),
                stage_store=store,
            )
        return receipt_id

    def run_pair(
        receipt_id: str,
        nonce_a: str,
        ret_a: str,
        nonce_b: str,
        ret_b: str,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        results: list[dict[str, Any]] = []
        errors: list[str] = []
        barrier = threading.Barrier(2)

        def worker(nonce: str, retention: str) -> None:
            barrier.wait()
            try:
                with factory() as session:
                    outcome = stage_selection.consume_receipt(
                        session,
                        profile_id=profile_id,
                        receipt_id=receipt_id,
                        claim_nonce=nonce,
                        retention=retention,
                        identity=identity,
                        snapshot=read_live_stage_flag_snapshot(session),
                        stage_store=store,
                    )
                results.append(outcome)
            except stage_selection.StageActionError as error:
                errors.append(error.code)

        threads = [
            threading.Thread(target=worker, args=(nonce_a, ret_a)),
            threading.Thread(target=worker, args=(nonce_b, ret_b)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        return results, errors

    same_nonce = "s" * 40
    same_receipt = staged_and_claimed(same_nonce)
    results, errors = run_pair(same_receipt, same_nonce, "excerpt", same_nonce, "excerpt")
    assert errors == []
    assert len(results) == 2
    assert results[0]["result_evidence_id"] == results[1]["result_evidence_id"]
    with factory() as session:
        assert (
            len(
                list(
                    session.scalars(
                        select(StudyEvidence).where(StudyEvidence.profile_id == profile_id)
                    )
                )
            )
            == 1
        )
    diff_nonce = "r" * 40
    diff_receipt = staged_and_claimed(diff_nonce)
    results, errors = run_pair(diff_receipt, diff_nonce, "excerpt", diff_nonce, "reference_only")
    assert len(results) == 1 and errors == ["receipt_conflict"]
    with factory() as session:
        assert (
            len(
                list(
                    session.scalars(
                        select(StudyEvidence).where(StudyEvidence.profile_id == profile_id)
                    )
                )
            )
            == 2
        )


def test_pg_restore_purge_epoch_revocation_and_flag_snapshot(
    pg_engine: Engine, tmp_path: Path
) -> None:
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False)
    _user_id, profile_id, _other_profile_id, binding_id, token = _seed_pg(factory)
    store = StageSelectionStore()
    with factory() as session:
        binding = _binding_for(session, profile_id, token)
        staged = stage_selection.execute_stage_selection(
            session,
            binding=binding,
            arguments=_stage_arguments(),
            stage_store=store,
            snapshot=read_live_stage_flag_snapshot(session),
        )
        session.commit()
        assert staged["status"] == "staged"
    snapshots: list[Any] = []

    def callback(session: Session, reason: str) -> bool:
        return force_stage_flag_off(
            session,
            reason=reason,
            audit_mode="savepoint",
            stage_store=store,
            snapshot_setter=None,
        )

    result = recover_after_restore(
        factory,
        data_dir=tmp_path,
        manage_stage_flag=True,
        stage_flag_callback=callback,
        snapshot_setter=snapshots.append,
    )
    assert result.bumped is True
    with factory() as session:
        snapshot = read_live_stage_flag_snapshot(session)
        assert snapshot is not None and snapshot[0] == "0"
        assert snapshots and snapshots[-1] == snapshot
        assert list(session.scalars(select(ContextReceipt))) == []
        audits = list(
            session.scalars(
                select(AuditEvent).where(AuditEvent.action == "mcp.stage.restore_reset")
            )
        )
        assert len(audits) == 1
        binding_row = session.get(McpBinding, binding_id)
        assert binding_row is not None and binding_row.revoked_at is not None
        with pytest.raises(McpAuthError):
            binding_service.verify_binding_token(session, token)
    assert store.entry_count() == 0
    with factory() as session:
        session.execute(delete(ContextReceipt))
        session.commit()
