"""Plan 243 H1B T2a migration: stage receipts schema, checks, triggers, downgrade."""

from __future__ import annotations

import os
import socket
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from alembic.config import Config
from sqlalchemy import Table, create_engine, text
from sqlalchemy.dialects import sqlite
from sqlalchemy.dialects.postgresql.base import PGDialect
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateTable

from alembic import command
from app.domain.models import ContextReceipt
from app.services.mcp.bindings import ensure_epoch_ready
from app.services.mcp.stage_flag import (
    FLAG_KEY,
    GENERATION_KEY,
    PG_FUNCTION,
    PG_TRIGGER,
    SQLITE_TRIGGER_INS,
    SQLITE_TRIGGER_UPD,
    StageFlagError,
    force_stage_flag_off,
    read_live_stage_flag_snapshot,
    seed_stage_flag_boot,
)

# gate-allow: DATABASE_URL (module local; the env read is SA_TEST_DATABASE_URL)
DATABASE_URL = os.environ.get("SA_TEST_DATABASE_URL", "")
NOW = "2026-12-20 10:00:00"


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _insert_minimum(conn: sqlite3.Connection, table: str, values: dict[str, object]) -> None:
    columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
    row: dict[str, object] = dict(values)
    for _cid, name, col_type, notnull, default, _pk in columns:
        if name in row or not notnull or default is not None:
            continue
        upper = str(col_type).upper()
        if "INT" in upper or "BOOL" in upper or "FLOAT" in upper:
            row[name] = 0
        elif "DATE" in upper or "TIME" in upper:
            row[name] = NOW
        else:
            row[name] = ""
    names = list(row)
    sql = f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})"
    conn.execute(sql, [row[name] for name in names])


def _seed_binding(conn: sqlite3.Connection) -> tuple[str, str, str]:
    user_id = uuid.uuid4().hex
    profile_id = uuid.uuid4().hex
    binding_id = uuid.uuid4().hex
    _insert_minimum(
        conn,
        "users",
        {
            "id": user_id,
            "email": f"{user_id[:12]}@study.local",
            "password_hash": "x",
            "is_active": 1,
            "is_admin": 0,
            "token_version": 1,
        },
    )
    _insert_minimum(
        conn,
        "profiles",
        {"id": profile_id, "user_id": user_id, "name": "Default", "is_default": 1},
    )
    _insert_minimum(
        conn,
        "mcp_bindings",
        {
            "id": binding_id,
            "user_id": user_id,
            "profile_id": profile_id,
            "client_id": "stage-harness",
            "client_kind": "harness",
            "token_hash": uuid.uuid4().hex + uuid.uuid4().hex,
            "scopes": '["study.stage"]',
            "expires_at": "2027-01-20 10:00:00",
            "epoch": 1,
            "legacy_local_only": 0,
        },
    )
    return user_id, profile_id, binding_id


def _receipt_values(profile_id: str, binding_id: str, **overrides: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": uuid.uuid4().hex,
        "profile_id": profile_id,
        "binding_id": binding_id,
        "binding_epoch": 1,
        "client_id": "stage-harness",
        "client_kind": "harness",
        "created_via": "external_harness",
        "operation_id": str(uuid.uuid4()),
        "request_mac": "a" * 64,
        "request_mac_version": "v1",
        "status": "staged",
        "expire_reason": None,
        "intent": "explain",
        "selection_kind": "text",
        "has_question": 0,
        "byte_size": 128,
        "suggested_course_id": None,
        "suggested_node_id": None,
        "claim_nonce_hash": None,
        "claim_session_hash": None,
        "claim_mac_version": None,
        "claimed_at": None,
        "decided_at": None,
        "result_evidence_id": None,
        "retention": None,
        "created_at": NOW,
        "updated_at": NOW,
        "expires_at": "2026-12-20 10:10:00",
        "purge_after": "2026-12-21 10:10:00",
    }
    base.update(overrides)
    return base


def _insert_receipt(
    conn: sqlite3.Connection,
    profile_id: str,
    binding_id: str,
    **overrides: object,
) -> None:
    row = _receipt_values(profile_id, binding_id, **overrides)
    names = list(row)
    conn.execute(
        f"INSERT INTO context_receipts ({', '.join(names)}) "
        f"VALUES ({', '.join('?' for _ in names)})",
        [row[name] for name in names],
    )


def _trigger_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' "
            "AND name LIKE 'trg_mcp_stage_enabled%'"
        )
    }


def _generation(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT value FROM instance_settings WHERE key = ?", (GENERATION_KEY,)
    ).fetchone()
    assert row is not None
    return str(row[0])


def _flag(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT value FROM instance_settings WHERE key = ?", (FLAG_KEY,)).fetchone()
    return None if row is None else str(row[0])


def test_migration_schema_checks_composite_ownership_and_downgrade(tmp_path: Path) -> None:
    db_path = tmp_path / "stage.sqlite3"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    raw.execute("PRAGMA foreign_keys=ON")
    assert _generation(raw) == "0"
    assert _trigger_names(raw) == {SQLITE_TRIGGER_INS, SQLITE_TRIGGER_UPD}
    assert _flag(raw) is None

    indexes = {row[1] for row in raw.execute("PRAGMA index_list(context_receipts)")}
    assert {
        "uq_context_receipts_binding_operation",
        "ix_context_receipts_profile_status_created",
        "ix_context_receipts_profile_created",
        "ix_context_receipts_binding_epoch_status",
        "ix_context_receipts_expires",
        "ix_context_receipts_purge_after",
        "ix_context_receipts_suggested_course",
    } <= indexes
    assert any(
        row[1] == "uq_mcp_bindings_id_profile"
        for row in raw.execute("PRAGMA index_list(mcp_bindings)")
    )
    assert any(
        row[1] == "uq_courses_id_profile" for row in raw.execute("PRAGMA index_list(courses)")
    )
    evidence_columns = {row[1] for row in raw.execute("PRAGMA table_info(study_evidence)")}
    assert "client_binding_id" in evidence_columns

    _user_id, profile_id, binding_id = _seed_binding(raw)
    other_user = uuid.uuid4().hex
    other_profile = uuid.uuid4().hex
    other_binding = uuid.uuid4().hex
    _insert_minimum(
        raw,
        "users",
        {
            "id": other_user,
            "email": f"{other_user[:12]}@study.local",
            "password_hash": "x",
            "is_active": 1,
            "is_admin": 0,
            "token_version": 1,
        },
    )
    _insert_minimum(
        raw,
        "profiles",
        {"id": other_profile, "user_id": other_user, "name": "Other", "is_default": 1},
    )
    _insert_minimum(
        raw,
        "mcp_bindings",
        {
            "id": other_binding,
            "user_id": other_user,
            "profile_id": other_profile,
            "client_id": "other-harness",
            "client_kind": "harness",
            "token_hash": "b" * 64,
            "scopes": '["study.stage"]',
            "expires_at": "2027-01-20 10:00:00",
            "epoch": 1,
            "legacy_local_only": 0,
        },
    )

    _insert_receipt(raw, profile_id, binding_id)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(raw, profile_id, binding_id, operation_id="STAGE-SENTINEL-OP")
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(raw, profile_id, binding_id, operation_id=str(uuid.uuid1()))
    for bad_epoch in (0, -1):
        with pytest.raises(sqlite3.IntegrityError):
            _insert_receipt(
                raw,
                profile_id,
                binding_id,
                operation_id=str(uuid.uuid4()),
                binding_epoch=bad_epoch,
            )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            other_profile,
            binding_id,
            operation_id=str(uuid.uuid4()),
        )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            profile_id,
            binding_id,
            operation_id=str(uuid.uuid4()),
            status="consumed",
            decided_at=NOW,
            retention="excerpt",
        )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            profile_id,
            binding_id,
            operation_id=str(uuid.uuid4()),
            status="staged",
            expire_reason="ttl_expired",
        )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            profile_id,
            binding_id,
            operation_id=str(uuid.uuid4()),
            status="claimed",
        )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            profile_id,
            binding_id,
            operation_id=str(uuid.uuid4()),
            byte_size=65537,
        )
    consumed_id = str(uuid.uuid4())
    _insert_receipt(
        raw,
        profile_id,
        binding_id,
        operation_id=consumed_id,
        status="consumed",
        claim_nonce_hash="c" * 64,
        claim_session_hash="d" * 64,
        claim_mac_version="v1",
        claimed_at=NOW,
        decided_at=NOW,
        result_evidence_id=uuid.uuid4().hex,
        retention="excerpt",
    )
    revoked_id = str(uuid.uuid4())
    _insert_receipt(
        raw,
        profile_id,
        binding_id,
        operation_id=revoked_id,
        status="revoked",
        expire_reason="binding_revoked",
        decided_at=NOW,
    )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            profile_id,
            binding_id,
            operation_id=str(uuid.uuid4()),
            status="expired",
            expire_reason=None,
            decided_at=NOW,
        )
    with pytest.raises(sqlite3.IntegrityError):
        _insert_receipt(
            raw,
            profile_id,
            binding_id,
            operation_id=consumed_id,
        )

    raw.execute(
        "INSERT INTO mcp_audit (id, created_via, tool, outcome, created_at) "
        "VALUES (?, 'local_ipc', 'study_stage_selection', 'ok', ?)",
        (uuid.uuid4().hex, NOW),
    )
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO mcp_audit (id, created_via, tool, outcome, created_at) "
            "VALUES (?, 'bad_via', 'study_stage_selection', 'ok', ?)",
            (uuid.uuid4().hex, NOW),
        )
    raw.commit()
    raw.close()

    command.downgrade(cfg, "0054_study_ai_user_scope")
    raw = sqlite3.connect(db_path)
    raw.execute("PRAGMA foreign_keys=ON")
    tables = {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "context_receipts" not in tables
    assert _trigger_names(raw) == set()
    assert _flag(raw) == "0"
    assert (
        raw.execute(
            "SELECT count(*) FROM instance_settings WHERE key = ?", (GENERATION_KEY,)
        ).fetchone()[0]
        == 0
    )
    assert "client_binding_id" not in {
        row[1] for row in raw.execute("PRAGMA table_info(study_evidence)")
    }
    assert not any(
        row[1] == "uq_mcp_bindings_id_profile"
        for row in raw.execute("PRAGMA index_list(mcp_bindings)")
    )
    assert not any(
        row[1] == "uq_courses_id_profile" for row in raw.execute("PRAGMA index_list(courses)")
    )
    audit_rows = list(
        raw.execute("SELECT created_via FROM mcp_audit WHERE tool = 'study_stage_selection'")
    )
    assert audit_rows == [("stdio",)]
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO mcp_audit (id, created_via, tool, outcome, created_at) "
            "VALUES (?, 'local_ipc', 'study_stage_selection', 'ok', ?)",
            (uuid.uuid4().hex, NOW),
        )
    raw.close()

    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    assert _trigger_names(raw) == {SQLITE_TRIGGER_INS, SQLITE_TRIGGER_UPD}
    assert _generation(raw) == "0"
    assert _flag(raw) == "0"
    raw.close()


def test_context_receipts_model_compiles_portable_dialect_uuid_checks() -> None:
    table = cast(Table, ContextReceipt.__table__)
    pg_dialect_cls: Any = PGDialect
    sqlite_ddl = str(CreateTable(table).compile(dialect=sqlite.dialect()))
    pg_ddl = str(CreateTable(table).compile(dialect=pg_dialect_cls()))
    assert "binding_epoch >= 1" in sqlite_ddl and "binding_epoch >= 1" in pg_ddl
    assert "operation_id GLOB" in sqlite_ddl
    assert "operation_id ~" not in sqlite_ddl
    assert "operation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-" in pg_ddl
    assert "operation_id GLOB" not in pg_ddl
    assert sqlite_ddl.count("operation_id_uuidv4") == 1
    assert pg_ddl.count("operation_id_uuidv4") == 1


def test_sqlite_two_trigger_set_once_no_duplicates_or_double_increment(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "triggers.sqlite3"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    assert _trigger_names(raw) == {SQLITE_TRIGGER_INS, SQLITE_TRIGGER_UPD}
    raw.execute(
        "INSERT INTO instance_settings (key, value, updated_at) VALUES (?, '1', ?)",
        (FLAG_KEY, NOW),
    )
    assert _generation(raw) == "1"
    raw.execute("UPDATE instance_settings SET value = '1' WHERE key = ?", (FLAG_KEY,))
    assert _generation(raw) == "1"
    raw.execute(
        "UPDATE instance_settings SET updated_at = '2026-12-20 10:05:00' WHERE key = ?",
        (FLAG_KEY,),
    )
    assert _generation(raw) == "1"
    raw.execute(
        "INSERT INTO instance_settings (key, value, updated_at) VALUES ('other', 'x', ?)",
        (NOW,),
    )
    assert _generation(raw) == "1"
    raw.execute("UPDATE instance_settings SET value = '5' WHERE key = ?", (GENERATION_KEY,))
    assert _generation(raw) == "5"
    raw.execute("UPDATE instance_settings SET value = '0' WHERE key = ?", (FLAG_KEY,))
    assert _generation(raw) == "6"
    raw.execute("UPDATE instance_settings SET value = '1' WHERE key = ?", (FLAG_KEY,))
    assert _generation(raw) == "7"
    raw.commit()
    raw.close()

    engine = create_engine(f"sqlite:///{db_path}")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    snapshots: list[Any] = []
    try:
        with factory() as session:
            reset = force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="savepoint",
                snapshot_setter=snapshots.append,
            )
            assert reset is True
            session.commit()
        with factory() as session:
            live = read_live_stage_flag_snapshot(session)
            assert live is not None
            assert snapshots == [live]
            assert live[0] == "0"
            assert live[2] == 8
            second = force_stage_flag_off(
                session,
                reason="restore",
                audit_mode="savepoint",
                snapshot_setter=snapshots.append,
            )
            assert second is False
            session.commit()
        with factory() as session:
            final_live = read_live_stage_flag_snapshot(session)
            assert final_live is not None
            assert final_live[2] == 8
            rows = session.execute(text("SELECT action, details FROM audit_events")).fetchall()
            assert len(rows) == 1
            assert rows[0][0] == "mcp.stage.restore_reset"
            details = rows[0][1]
            if isinstance(details, str):
                import json

                details = json.loads(details)
            assert details["receipts_deleted"] == "false"
            assert details["payloads_cleared"] == "false"
            assert details["reason"] == "restore"
    finally:
        engine.dispose()


def test_downgrade_absent_row_inserts_zero_reupgrade_env_true_stays_off(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "study.sqlite3"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    assert _flag(raw) is None
    raw.close()
    command.downgrade(cfg, "0054_study_ai_user_scope")
    raw = sqlite3.connect(db_path)
    assert _flag(raw) == "0"
    raw.close()
    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    assert _flag(raw) == "0"
    assert _generation(raw) == "0"
    assert _trigger_names(raw) == {SQLITE_TRIGGER_INS, SQLITE_TRIGGER_UPD}
    raw.close()

    from conftest import AnonymousTestClient

    from app.core.config import Settings
    from app.main import create_app

    app = create_app(
        Settings(
            data_dir=tmp_path,
            config_dir=tmp_path / "config",
            spa_dist=tmp_path / "no-spa",
            log_level="WARNING",
            app_env="test",
            mcp_stage_enabled=True,
        )
    )
    with AnonymousTestClient(app) as _client:
        snapshot = app.state.mcp_stage_flag_snapshot
    assert snapshot is not None and snapshot[0] == "0"
    raw = sqlite3.connect(db_path)
    assert _flag(raw) == "0"
    raw.close()


def test_downgrade_drops_trigger_generation_and_reupgrade_idempotent(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "roundtrip.sqlite3"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    raw.execute(
        "INSERT INTO instance_settings (key, value, updated_at) VALUES (?, '1', ?)",
        (FLAG_KEY, NOW),
    )
    raw.commit()
    raw.close()
    command.downgrade(cfg, "0054_study_ai_user_scope")
    raw = sqlite3.connect(db_path)
    assert _trigger_names(raw) == set()
    assert _flag(raw) == "0"
    assert (
        raw.execute(
            "SELECT count(*) FROM instance_settings WHERE key = ?", (GENERATION_KEY,)
        ).fetchone()[0]
        == 0
    )
    raw.close()
    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    assert _trigger_names(raw) == {SQLITE_TRIGGER_INS, SQLITE_TRIGGER_UPD}
    assert _flag(raw) == "0"
    assert _generation(raw) == "0"
    raw.execute("UPDATE instance_settings SET value = '1' WHERE key = ?", (FLAG_KEY,))
    assert _generation(raw) == "1"
    raw.execute("UPDATE instance_settings SET value = '1' WHERE key = ?", (FLAG_KEY,))
    assert _generation(raw) == "1"
    raw.close()


@pytest.mark.skipif(not DATABASE_URL, reason="SA_TEST_DATABASE_URL is required")
def test_pg_stage_runtime_reset_works_under_dml_only_role(
    pg_scratch: tuple[Engine, str], tmp_path: Path
) -> None:
    engine, _url = pg_scratch
    role = f"stage_dml_{uuid.uuid4().hex[:10]}"
    with engine.begin() as conn:
        conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
        conn.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
        conn.execute(
            text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{role}"')
        )
        conn.execute(text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"'))
    try:
        with engine.connect() as conn:
            try:
                conn.execute(text(f'SET ROLE "{role}"'))
                conn.commit()
                assert conn.execute(text("SELECT current_user")).scalar_one() == role
                assert not conn.execute(
                    text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
                ).scalar_one()
                factory = sessionmaker(
                    bind=conn,
                    expire_on_commit=False,
                    join_transaction_mode="commit_as_joined",
                )
                snapshot = seed_stage_flag_boot(factory, env_enabled=False)
                assert snapshot[0] == "0"
                with factory() as session:
                    session.execute(
                        text(
                            "UPDATE instance_settings SET value = '1', updated_at = NOW() "
                            "WHERE key = :key"
                        ),
                        {"key": FLAG_KEY},
                    )
                    session.commit()
                with factory() as session:
                    live = read_live_stage_flag_snapshot(session)
                    assert live is not None and live[0] == "1"
                    reset = force_stage_flag_off(
                        session,
                        reason="restore",
                        audit_mode="savepoint",
                    )
                    assert reset is True
                    session.commit()
                with factory() as session:
                    live = read_live_stage_flag_snapshot(session)
                    assert live is not None and live[0] == "0"
                    audit_count = session.execute(
                        text(
                            "SELECT count(*) FROM audit_events "
                            "WHERE action = 'mcp.stage.restore_reset'"
                        )
                    ).scalar_one()
                    assert audit_count == 1
                with factory() as session:
                    session.execute(
                        text(
                            "UPDATE instance_settings SET value = '1', updated_at = NOW() "
                            "WHERE key = :key"
                        ),
                        {"key": FLAG_KEY},
                    )
                    session.commit()

                def callback(session: Any, reason: str) -> bool:
                    return force_stage_flag_off(
                        session,
                        reason=reason,
                        audit_mode="savepoint",
                    )

                result = ensure_epoch_ready(
                    factory,
                    data_dir=tmp_path,
                    initialize_if_missing=True,
                    force_restore_bump=True,
                    manage_stage_flag=True,
                    stage_flag_callback=callback,
                )
                assert result.bumped is True
                with factory() as session:
                    final = read_live_stage_flag_snapshot(session)
                    assert final is not None and final[0] == "0"
            finally:
                conn.rollback()
                conn.execute(text("RESET ROLE"))
                conn.commit()
    finally:
        with engine.begin() as conn:
            conn.execute(
                text(f'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM "{role}"')
            )
            conn.execute(
                text(f'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM "{role}"')
            )
            conn.execute(text(f'REVOKE ALL PRIVILEGES ON SCHEMA public FROM "{role}"'))
            conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))


@pytest.mark.skipif(not DATABASE_URL, reason="SA_TEST_DATABASE_URL is required")
def test_pg_stage_dml_only_role_missing_or_wrong_trigger_objects_fail_content_free_without_mutation(
    pg_scratch: tuple[Engine, str],
) -> None:
    engine, _url = pg_scratch
    role = f"stage_dml_neg_{uuid.uuid4().hex[:8]}"
    schema = "public"
    func_def = ""
    with engine.begin() as conn:
        schema = str(conn.execute(text("SELECT current_schema()")).scalar_one())
        conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
        conn.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
        conn.execute(
            text(
                f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schema} TO "{role}"'
            )
        )
        conn.execute(text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {schema} TO "{role}"'))
        conn.execute(
            text(
                "INSERT INTO instance_settings (key, value, updated_at) VALUES (:key, '1', NOW())"
            ),
            {"key": FLAG_KEY},
        )
        func_def = str(
            conn.execute(
                text(
                    "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = :schema AND p.proname = :name"
                ),
                {"schema": schema, "name": PG_FUNCTION},
            ).scalar_one()
        )

    def _assert_unchanged_failure() -> None:
        with engine.connect() as conn:
            try:
                conn.execute(text(f'SET ROLE "{role}"'))
                conn.commit()
                assert not conn.execute(
                    text("SELECT has_schema_privilege(current_user, :schema, 'CREATE')"),
                    {"schema": schema},
                ).scalar_one()
                factory = sessionmaker(
                    bind=conn,
                    expire_on_commit=False,
                    join_transaction_mode="commit_as_joined",
                )
                with pytest.raises(StageFlagError) as raised, factory() as session:
                    force_stage_flag_off(
                        session,
                        reason="restore",
                        audit_mode="savepoint",
                    )
                assert raised.value.code == "stage_flag_reset_failed"
                assert raised.value.args == ("stage_flag_reset_failed",)
                assert str(raised.value) == "stage_flag_reset_failed"
            finally:
                conn.rollback()
                conn.execute(text("RESET ROLE"))
                conn.commit()
        with engine.connect() as conn:
            assert (
                conn.execute(
                    text("SELECT value FROM instance_settings WHERE key = :key"),
                    {"key": FLAG_KEY},
                ).scalar_one()
                == "1"
            )
            assert (
                conn.execute(
                    text("SELECT value FROM instance_settings WHERE key = :key"),
                    {"key": GENERATION_KEY},
                ).scalar_one()
                == "1"
            )
            assert (
                conn.execute(
                    text(
                        "SELECT count(*) FROM audit_events WHERE action = 'mcp.stage.restore_reset'"
                    )
                ).scalar_one()
                == 0
            )

    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    f'CREATE OR REPLACE FUNCTION "{schema}"."{PG_FUNCTION}"() '
                    "RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$"
                )
            )
        _assert_unchanged_failure()
        with engine.begin() as conn:
            conn.exec_driver_sql(func_def)
        with engine.begin() as conn:
            conn.execute(
                text(f'DROP TRIGGER IF EXISTS {PG_TRIGGER} ON "{schema}".instance_settings')
            )
        _assert_unchanged_failure()
        with engine.begin() as conn:
            conn.execute(text(f'DROP FUNCTION IF EXISTS "{schema}"."{PG_FUNCTION}"()'))
        _assert_unchanged_failure()
    finally:
        with engine.begin() as conn:
            conn.execute(
                text(f'REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA "{schema}" FROM "{role}"')
            )
            conn.execute(
                text(f'REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA "{schema}" FROM "{role}"')
            )
            conn.execute(text(f'REVOKE ALL PRIVILEGES ON SCHEMA "{schema}" FROM "{role}"'))
            conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))


@pytest.fixture
def pg_scratch() -> Iterator[tuple[Engine, str]]:
    if not DATABASE_URL:
        pytest.skip("SA_TEST_DATABASE_URL is not set")
    saved = {name: socket.socket.__dict__.get(name) for name in ("connect", "connect_ex")}
    for name, original in saved.items():
        if original is not None:
            delattr(socket.socket, name)
    base = make_url(DATABASE_URL)
    name = f"{base.database or 'postgres'}_stagetest_{uuid.uuid4().hex[:8]}"
    maintenance = create_engine(base.set(database="postgres"), poolclass=NullPool)
    try:
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        url = base.set(database=name)
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", url.render_as_string(hide_password=False))
        command.upgrade(cfg, "head")
        engine = create_engine(url, poolclass=NullPool)
        try:
            yield engine, url.render_as_string(hide_password=False)
        finally:
            engine.dispose()
    finally:
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        maintenance.dispose()
        for attr, original in saved.items():
            if original is not None:
                setattr(socket.socket, attr, original)


@pytest.mark.skipif(not DATABASE_URL, reason="SA_TEST_DATABASE_URL is required")
def test_pg_trigger_insert_update_function_guard_ddl(
    pg_scratch: tuple[Engine, str],
) -> None:
    engine, _url = pg_scratch
    with engine.connect() as conn:
        trigger_def = conn.execute(
            text(
                "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                "WHERE tgname = :name AND NOT tgisinternal"
            ),
            {"name": PG_TRIGGER},
        ).scalar_one()
        func_def = conn.execute(
            text(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE p.proname = :name"
            ),
            {"name": PG_FUNCTION},
        ).scalar_one()
    assert "AFTER INSERT OR UPDATE ON" in trigger_def
    assert "NEW.key" in trigger_def and "mcp_stage_enabled" in trigger_def
    assert "mcp_stage_enabled_generation_bump" in trigger_def
    assert "TG_OP = 'INSERT'" in func_def
    assert "TG_OP = 'UPDATE'" in func_def
    assert "IS DISTINCT FROM OLD.value" in func_def
    assert func_def.index("TG_OP = 'INSERT'") < func_def.index("OLD.value")


@pytest.mark.skipif(not DATABASE_URL, reason="SA_TEST_DATABASE_URL is required")
def test_pg_trigger_function_drop_recreate_idempotent_no_duplicate_increment(
    pg_scratch: tuple[Engine, str],
) -> None:
    engine, url = pg_scratch
    with engine.begin() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = :name AND NOT tgisinternal"),
                {"name": PG_TRIGGER},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "0"
        )
        conn.execute(
            text(
                "INSERT INTO instance_settings (key, value, updated_at) VALUES (:key, '1', NOW())"
            ),
            {"key": FLAG_KEY},
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "1"
        )
        conn.execute(
            text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
            {"key": FLAG_KEY},
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "1"
        )
        conn.execute(
            text("UPDATE instance_settings SET value = '0' WHERE key = :key"),
            {"key": FLAG_KEY},
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "2"
        )
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.downgrade(cfg, "0054_study_ai_user_scope")
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = :name AND NOT tgisinternal"),
                {"name": PG_TRIGGER},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_proc p JOIN pg_namespace n "
                    "ON n.oid = p.pronamespace WHERE p.proname = :name"
                ),
                {"name": PG_FUNCTION},
            ).scalar_one()
            == 0
        )
        row = conn.execute(
            text("SELECT value FROM instance_settings WHERE key = :key"),
            {"key": FLAG_KEY},
        ).fetchone()
        assert row is not None and row[0] == "0"
        assert (
            conn.execute(
                text("SELECT count(*) FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == 0
        )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = :name AND NOT tgisinternal"),
                {"name": PG_TRIGGER},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "0"
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": FLAG_KEY},
            ).scalar_one()
            == "0"
        )
        conn.execute(
            text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
            {"key": FLAG_KEY},
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "1"
        )


@pytest.mark.skipif(not DATABASE_URL, reason="SA_TEST_DATABASE_URL is required")
def test_pg_downgrade_drops_trigger_and_function_reupgrade_recreates_once(
    pg_scratch: tuple[Engine, str],
) -> None:
    engine, url = pg_scratch
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO instance_settings (key, value, updated_at) VALUES (:key, '1', NOW())"
            ),
            {"key": FLAG_KEY},
        )
    command.downgrade(cfg, "0054_study_ai_user_scope")
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = :name AND NOT tgisinternal"),
                {"name": PG_TRIGGER},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_proc p JOIN pg_namespace n "
                    "ON n.oid = p.pronamespace WHERE p.proname = :name"
                ),
                {"name": PG_FUNCTION},
            ).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": FLAG_KEY},
            ).scalar_one()
            == "0"
        )
        assert (
            conn.execute(
                text("SELECT count(*) FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == 0
        )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = :name AND NOT tgisinternal"),
                {"name": PG_TRIGGER},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "0"
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": FLAG_KEY},
            ).scalar_one()
            == "0"
        )
        conn.execute(
            text("UPDATE instance_settings SET value = '1' WHERE key = :key"),
            {"key": FLAG_KEY},
        )
        assert (
            conn.execute(
                text("SELECT value FROM instance_settings WHERE key = :key"),
                {"key": GENERATION_KEY},
            ).scalar_one()
            == "1"
        )
