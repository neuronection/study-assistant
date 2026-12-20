"""PostgreSQL twin of the full Alembic chain (ADR-0022 S3 dialect twins).

Skipped unless ``SA_TEST_DATABASE_URL`` points at a disposable PostgreSQL
server. A scratch database is created on that server, migrated to head,
inspected, and dropped again — the caller's database is never touched.
"""

import os
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from filelock import FileLock
from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.engine import Engine, RowMapping, make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from alembic import command
from app.core import config as app_config
from app.core import secrets as secret_store
from app.core.config import Settings
from app.domain.models import (
    ChatMessage,
    ChatMessageEvidence,
    ChatSession,
    Chunk,
    Course,
    DeletedItem,
    Extraction,
    Material,
    Note,
    NoteEvidence,
    OperationLedger,
    Profile,
    StudyEvidence,
    User,
    VectorSpace,
)
from app.services.platform import evidence as evidence_service
from app.services.platform import trash
from app.services.platform.evidence import (
    TRASH_EVIDENCE_LOCK_KEY_1,
    TRASH_EVIDENCE_LOCK_KEY_2,
    TRASH_EVIDENCE_LOCK_TIMEOUT_MS,
    EvidenceNotFound,
    TrashBusyError,
    TrashLockTimeout,
    acquire_trash_evidence_lock,
    create_paste_evidence,
    link_note_evidence,
    purge_orphan_evidence,
    run_orphan_evidence_sweep,
    update_evidence_retention,
    verify_quote_text,
)
from app.storage import vectors
from app.storage.vector_contract import content_hash, space_key
from app.storage.vector_schema import index_table_name

# gate-allow: DATABASE_URL (module local; the env read is SA_TEST_DATABASE_URL)
DATABASE_URL = os.environ.get("SA_TEST_DATABASE_URL", "")

if not DATABASE_URL:
    pytest.skip(
        "SA_TEST_DATABASE_URL is not set — the PostgreSQL migration twin needs a disposable server",
        allow_module_level=True,
    )


# xdist workers each build their own scratch database; the full Alembic
# chain must not run concurrently on the server or it exhausts PostgreSQL's
# lock table (max_locks_per_transaction).
_MIGRATION_LOCK = FileLock(os.path.join(tempfile.gettempdir(), "sa-mig-pg-migrations.lock"))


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


def _columns(engine: Engine, table: str) -> dict[str, RowMapping]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :table_name"
            ),
            {"table_name": table},
        ).mappings()
        return {row["column_name"]: row for row in rows}


def _scalar(engine: Engine, statement: str, params: dict[str, Any] | None = None) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(statement), params or {}).scalar()


def _relation_exists(engine: Engine, name: str) -> bool:
    return _scalar(engine, "SELECT to_regclass(:name)", {"name": name}) is not None


def _rows(engine: Engine, statement: str) -> list[RowMapping]:
    with engine.connect() as conn:
        return list(conn.execute(text(statement)).mappings())


@contextmanager
def _scratch_database() -> Iterator[tuple[Config, Engine]]:
    """A throwaway database on the configured server plus an alembic config."""
    base = make_url(DATABASE_URL)
    scratch = f"{base.database or 'postgres'}_migtest_{uuid.uuid4().hex[:8]}"
    scratch_url = base.set(database=scratch)
    maintenance = create_engine(base.set(database="postgres"), poolclass=NullPool)
    engine: Engine | None = None
    try:
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'CREATE DATABASE "{scratch}"'))
        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option(
            "sqlalchemy.url", scratch_url.render_as_string(hide_password=False)
        )
        engine = create_engine(scratch_url, poolclass=NullPool)
        yield alembic_cfg, engine
    finally:
        if engine is not None:
            engine.dispose()
        with maintenance.connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
        maintenance.dispose()


def _seed_v1_store(engine: Engine) -> dict[str, Any]:
    """Seed the pre-0012 shape (ORM rows + the runtime v1 vector tables)."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        user = User(email="pg-migration@test.local", password_hash=None)
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, name="Default", is_default=True)
        session.add(profile)
        session.flush()
        # Seed with raw SQL, not the ORM: the fixture must run at 0011, but the
        # current Course model carries columns added later (0036 language).
        course_id = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO courses "
                "(id, profile_id, title, origin, hidden, created_at, updated_at) "
                "VALUES (:id, :profile_id, :title, 'manual', false, now(), now())"
            ),
            {"id": course_id, "profile_id": profile.id, "title": "PostgreSQL migration"},
        )
        session.flush()
        material = Material(
            profile_id=profile.id,
            course_id=course_id,
            kind="md",
            title="Notes",
            filename="notes.md",
            status="ready",
        )
        session.add(material)
        session.flush()
        extraction = Extraction(
            material_id=material.id,
            extractor="test",
            blocks=[{"type": "text", "md": "alpha\n\nbeta"}],
            markdown="alpha\n\nbeta",
        )
        session.add(extraction)
        session.flush()
        chunks = [
            Chunk(extraction_id=extraction.id, ordinal=0, text="alpha"),
            Chunk(extraction_id=extraction.id, ordinal=1, text="beta"),
        ]
        session.add_all(chunks)
        session.commit()
        chunk_ids = [str(chunk.id) for chunk in chunks]
        vectors.store(
            session,
            chunk_ids,
            [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]],
            "v1-model",
        )
        session.commit()
        return {
            "profile_id": str(profile.id),
            "material_id": str(material.id),
            "chunk_ids": chunk_ids,
        }


@pytest.fixture(scope="module")
def migrated_pg(_loopback_sockets: None) -> Iterator[Engine]:
    """A scratch database on the same server, migrated to head."""
    with _scratch_database() as (alembic_cfg, engine):
        with _MIGRATION_LOCK:
            command.upgrade(alembic_cfg, "head")
        yield engine


@pytest.fixture(scope="module")
def seeded_vector_pg(
    _loopback_sockets: None,
) -> Iterator[tuple[Config, Engine, dict[str, Any]]]:
    """A scratch database at 0011 with a real v1 store, migrated to head."""
    with _scratch_database() as (alembic_cfg, engine):
        with _MIGRATION_LOCK:
            command.upgrade(alembic_cfg, "0011_retrieval_run_actions")
        seeded = _seed_v1_store(engine)
        with _MIGRATION_LOCK:
            command.upgrade(alembic_cfg, "head")
        yield alembic_cfg, engine, seeded


def test_upgrade_reaches_head(migrated_pg: Engine) -> None:
    """The migrated database sits at alembic's *current* head.

    The expected revision is derived from the migration scripts, never
    hardcoded — landing a new migration must not require editing tests.
    """
    expected = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    with migrated_pg.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == expected


def test_material_fts_has_tsvector_column(migrated_pg: Engine) -> None:
    columns = _columns(migrated_pg, "material_fts")
    assert columns["tsv"]["data_type"] == "tsvector"


def test_material_fts_trigram_has_search_text(migrated_pg: Engine) -> None:
    columns = _columns(migrated_pg, "material_fts_trigram")
    assert columns["search_text"]["data_type"] == "text"


def test_pg_trgm_extension_installed(migrated_pg: Engine) -> None:
    with migrated_pg.connect() as conn:
        extensions = {
            row[0] for row in conn.execute(text("SELECT extname FROM pg_extension")).fetchall()
        }
    assert "pg_trgm" in extensions


def test_profiles_shape(migrated_pg: Engine) -> None:
    columns = _columns(migrated_pg, "profiles")
    assert columns["user_id"]["is_nullable"] == "NO"


def test_step_up_proofs_shape(migrated_pg: Engine) -> None:
    """Plan 89's proof store exists with its family FK and unique pair."""
    columns = _columns(migrated_pg, "step_up_proofs")
    assert columns["family_id"]["is_nullable"] == "NO"
    assert columns["action"]["is_nullable"] == "NO"
    assert columns["methods"]["data_type"] == "jsonb"
    assert columns["issued_at"]["data_type"] == "timestamp with time zone"
    assert columns["expires_at"]["data_type"] == "timestamp with time zone"
    with migrated_pg.connect() as conn:
        fk = conn.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'fk_step_up_proofs_family_id'"
            )
        ).scalar_one()
        unique = conn.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'uq_step_up_proofs_family_action'"
            )
        ).scalar_one()
        index = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_step_up_proofs_expires_at'")
        ).scalar_one()
    assert "auth_sessions(id)" in fk
    assert "ON DELETE CASCADE" in fk
    assert "UNIQUE (family_id, action)" in unique
    assert "expires_at" in index


def test_persona_partial_uniques_are_enforced(migrated_pg: Engine) -> None:
    """Plan 87b partial uniques work on PostgreSQL, not only SQLite."""
    persona_columns = _columns(migrated_pg, "ai_personas")
    assert persona_columns["avatar"]["is_nullable"] == "YES"
    assert persona_columns["avatar"]["data_type"] == "jsonb"
    assert persona_columns["tags"]["is_nullable"] == "NO"
    assert persona_columns["tags"]["data_type"] == "jsonb"
    user_a, user_b = uuid.uuid4().hex, uuid.uuid4().hex
    profile_a, profile_b = uuid.uuid4().hex, uuid.uuid4().hex
    system_persona = uuid.uuid4().hex
    user_persona_a = uuid.uuid4().hex
    user_persona_b = uuid.uuid4().hex

    with migrated_pg.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (id, email, full_name, is_active, is_admin, "
                "failed_login_attempts, token_version, created_at, updated_at) "
                "VALUES (:id, :email, '', true, false, 0, 1, now(), now())"
            ),
            {"id": user_a, "email": "pg-persona-a@test.local"},
        )
        connection.execute(
            text(
                "INSERT INTO users (id, email, full_name, is_active, is_admin, "
                "failed_login_attempts, token_version, created_at, updated_at) "
                "VALUES (:id, :email, '', true, false, 0, 1, now(), now())"
            ),
            {"id": user_b, "email": "pg-persona-b@test.local"},
        )
        for profile_id, user_id in ((profile_a, user_a), (profile_b, user_b)):
            connection.execute(
                text(
                    "INSERT INTO profiles (id, user_id, name, is_default, created_at, "
                    "updated_at) VALUES (:id, :user_id, 'Default', true, now(), now())"
                ),
                {"id": profile_id, "user_id": user_id},
            )

        connection.execute(
            text(
                "INSERT INTO ai_personas "
                "(id, key, scope, name, name_normalized, description, icon, accent, "
                " avatar, tags, status, copyable, created_at, updated_at) "
                "VALUES (:id, 'system-key', 'system', 'System', 'system', '', "
                " 'sparkles', 'neutral', NULL, '[]'::jsonb, 'published', true, now(), now())"
            ),
            {"id": system_persona},
        )
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO ai_personas "
                    "(id, key, scope, name, name_normalized, description, icon, "
                    " accent, avatar, tags, status, copyable, created_at, updated_at) "
                    "VALUES (:id, 'system-key', 'system', 'Other', 'other', '', "
                    " 'sparkles', 'neutral', NULL, '[]'::jsonb, 'published', true, now(), now())"
                ),
                {"id": uuid.uuid4().hex},
            )

        for persona_id, user_id, profile_id in (
            (user_persona_a, user_a, profile_a),
            (user_persona_b, user_b, profile_b),
        ):
            connection.execute(
                text(
                    "INSERT INTO ai_personas "
                    "(id, key, scope, user_id, scope_ref, name, name_normalized, "
                    " description, icon, accent, avatar, tags, status, copyable, "
                    " created_at, updated_at) "
                    "VALUES (:id, 'mine', 'user', :user_id, :scope_ref, 'Mine', 'mine', "
                    " '', 'sparkles', 'neutral', NULL, '[]'::jsonb, 'published', true, "
                    " now(), now())"
                ),
                {"id": persona_id, "user_id": user_id, "scope_ref": profile_id},
            )
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO ai_personas "
                    "(id, key, scope, user_id, scope_ref, name, name_normalized, "
                    " description, icon, accent, avatar, tags, status, copyable, "
                    " created_at, updated_at) "
                    "VALUES (:id, 'mine', 'user', :user_id, :scope_ref, 'Mine', 'mine', "
                    " '', 'sparkles', 'neutral', NULL, '[]'::jsonb, 'published', true, "
                    " now(), now())"
                ),
                {
                    "id": uuid.uuid4().hex,
                    "user_id": user_a,
                    "scope_ref": profile_a,
                },
            )


def test_retrieval_ops_tables_and_job_result(migrated_pg: Engine) -> None:
    rollups = _columns(migrated_pg, "retrieval_query_rollups")
    assert rollups["space_id"]["is_nullable"] == "NO"
    assert rollups["latency_histogram"]["data_type"] == "json"
    assert rollups["latency_histogram_schema_version"]["is_nullable"] == "NO"
    snapshots = _columns(migrated_pg, "retrieval_coverage_snapshots")
    assert snapshots["ann_recall"]["is_nullable"] == "YES"
    assert snapshots["probe_size"]["is_nullable"] == "YES"
    jobs = _columns(migrated_pg, "jobs")
    assert jobs["result"]["data_type"] == "json"
    with migrated_pg.connect() as conn:
        check = conn.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_jobs_type_allowed'"
            )
        ).scalar_one()
    assert "VECTOR_REINDEX" in check
    assert "VECTOR_MAINTENANCE" in check
    assert "VECTOR_CUTOVER" in check


def test_alerts_and_generation_tag_tables(migrated_pg: Engine) -> None:
    interactions = _columns(migrated_pg, "ai_interactions")
    assert interactions["metadata"]["data_type"] == "json"
    assert interactions["metadata"]["is_nullable"] == "NO"
    assert interactions["metadata_schema_version"]["data_type"] == "smallint"
    assert interactions["metadata_schema_version"]["is_nullable"] == "NO"
    for table in ("notification_kinds", "notifications"):
        assert _relation_exists(migrated_pg, table)
    assert _columns(migrated_pg, "notifications")["dedup_key"]["is_nullable"] == "YES"
    with migrated_pg.connect() as conn:
        index = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_notifications_dedup_key'")
        ).scalar_one()
    assert "UNIQUE" in index
    assert "WHERE" in index
    assert "dedup_key IS NOT NULL" in index


def test_baseline_boolean_defaults_are_dialect_portable(migrated_pg: Engine) -> None:
    """Boolean ``server_default=0/1`` is a PostgreSQL DDL error.

    The pre-0012 chain shipped five such defaults in the baseline and one in
    ``0009_calendar_links``; a fresh PostgreSQL upgrade failed at
    ``CREATE TABLE courses``. They are SQLAlchemy ``false()``/``true()`` now.
    """
    expected = {
        ("courses", "hidden"): "false",
        ("material_sources", "mirror_subdirs"): "false",
        ("chat_sessions", "quizme"): "false",
        ("chat_quiz_pendings", "awaiting_answer"): "false",
        ("materials", "starred"): "false",
        ("calendar_links", "enabled"): "true",
    }
    with migrated_pg.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT table_name, column_name, column_default "
                "FROM information_schema.columns WHERE table_schema = 'public'"
            )
        ).mappings()
        defaults = {(row["table_name"], row["column_name"]): row["column_default"] for row in rows}
    for column, value in expected.items():
        assert defaults[column] == value


def test_decision_slots_seed_on_postgres(migrated_pg: Engine) -> None:
    """The slot seed reuses one bind parameter in target and predicate.

    PostgreSQL type-deduced the two occurrences as ``text`` vs
    ``character varying`` and rejected the statement; both are cast now.
    """
    slots = {
        row["requires"]
        for row in _rows(migrated_pg, "SELECT requires FROM default_task_assignments")
    }
    assert {
        "decision:tool-dispatch",
        "decision:boolean-gate",
        "decision:choice",
        "decision:score",
    } <= slots


def test_vector_space_backfill_shape_and_round_trip(
    seeded_vector_pg: tuple[Config, Engine, dict[str, Any]],
) -> None:
    """0012 maps the v1 store on PostgreSQL and survives downgrade/upgrade."""
    alembic_cfg, engine, seeded = seeded_vector_pg
    chunk_ids: list[str] = seeded["chunk_ids"]

    assert _relation_exists(engine, "chunk_vecs")
    assert _relation_exists(engine, "chunk_vec_ids")
    assert _scalar(engine, "SELECT count(*) FROM chunk_vecs") == 2

    space = _rows(
        engine, "SELECT id, name, model, dim, index_table, status, normalize FROM vector_spaces"
    )[0]
    physical = index_table_name("v1-chunk-vecs")
    assert physical == "vec_6833b849"
    assert space["id"] == "v1-chunk-vecs"
    assert space["name"] == "content"
    assert space["model"] == "v1-model"
    assert space["dim"] == 4
    assert space["index_table"] == physical
    assert space["status"] == "active"
    assert space["normalize"] is True
    assert _relation_exists(engine, physical)
    assert _scalar(engine, f"SELECT count(*) FROM {physical}") == 2
    assert (
        _scalar(
            engine,
            f"SELECT count(*) FROM {physical} v JOIN vector_records r ON r.id = v.record_id",
        )
        == 2
    )
    assert (
        _scalar(
            engine,
            "SELECT 1 FROM pg_indexes WHERE tablename = :table AND indexname = :index",
            {"table": physical, "index": f"ix_{physical}_hnsw"},
        )
        == 1
    )
    assert _scalar(engine, "SELECT count(*) FROM chunk_vecs") == 2

    v1_meta = {row["key"]: row["value"] for row in _rows(engine, "SELECT key, value FROM vec_meta")}
    assert v1_meta["model"] == space["model"]
    assert int(v1_meta["dim"]) == space["dim"]

    document = _rows(
        engine, "SELECT id, space_id, kind, source_id, profile_id FROM vector_documents"
    )[0]
    assert str(document["id"]) == seeded["material_id"]
    assert document["space_id"] == "v1-chunk-vecs"
    assert document["kind"] == "material"
    assert document["source_id"] == seeded["material_id"]
    assert str(document["profile_id"]) == seeded["profile_id"]

    records = _rows(
        engine,
        "SELECT id, document_id, space_id, view, chunk_index, rowid, "
        "content_hash, embedding FROM vector_records ORDER BY chunk_index",
    )
    assert len(records) == 2
    assert {str(record["id"]) for record in records} == set(chunk_ids)
    assert {str(record["document_id"]) for record in records} == {seeded["material_id"]}
    assert {record["space_id"] for record in records} == {"v1-chunk-vecs"}
    assert {record["view"] for record in records} == {"body"}
    assert [record["chunk_index"] for record in records] == [0, 1]
    assert [record["content_hash"] for record in records] == [
        content_hash("alpha"),
        content_hash("beta"),
    ]
    assert [record["embedding"] for record in records] == [None, None]

    v1_rowids = {int(row["rowid"]) for row in _rows(engine, "SELECT rowid FROM chunk_vec_ids")}
    metadata_rowids = {int(record["rowid"]) for record in records}
    assert metadata_rowids == v1_rowids == {vectors.rowid_for(chunk_id) for chunk_id in chunk_ids}

    assert _scalar(engine, "SELECT count(*) FROM retrieval_coverage_snapshots") == 0

    with engine.connect() as conn:
        constraints: dict[str, str] = {
            str(row[0]): str(row[1])
            for row in conn.execute(
                text(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname IN ('uq_vector_records_rowid', 'uq_vector_documents_source', "
                    "'ck_vector_spaces_status_allowed', 'ck_vector_records_view_allowed')"
                )
            )
        }
        indexes: dict[str, str] = {
            str(row[0]): str(row[1])
            for row in conn.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE indexname IN ('uq_vector_spaces_name_active', "
                    "'uq_jobs_idempotency_active', 'uq_jobs_lock_key_active')"
                )
            )
        }
    assert "UNIQUE" in constraints["uq_vector_records_rowid"]
    assert "UNIQUE" in constraints["uq_vector_documents_source"]
    assert "active" in constraints["ck_vector_spaces_status_allowed"]
    assert "body" in constraints["ck_vector_records_view_allowed"]
    assert "UNIQUE" in indexes["uq_vector_spaces_name_active"]
    for name in ("uq_jobs_idempotency_active", "uq_jobs_lock_key_active"):
        assert "UNIQUE" in indexes[name]
        assert "WHERE" in indexes[name]
        assert "queued" in indexes[name]
        assert "running" in indexes[name]
    assert _columns(engine, "jobs")["cancel_requested"]["is_nullable"] == "NO"

    with _MIGRATION_LOCK:
        command.downgrade(alembic_cfg, "0011_retrieval_run_actions")
    for table in ("vector_spaces", "vector_documents", "vector_records"):
        assert not _relation_exists(engine, table)
    assert not _relation_exists(engine, physical)
    assert _scalar(engine, "SELECT count(*) FROM chunk_vecs") == 2
    assert _scalar(engine, "SELECT count(*) FROM chunk_vec_ids") == 2
    assert _scalar(engine, "SELECT value FROM vec_meta WHERE key = 'model'") == "v1-model"

    with _MIGRATION_LOCK:
        command.upgrade(alembic_cfg, "head")
    assert _scalar(engine, "SELECT count(*) FROM vector_spaces") == 1
    assert _scalar(engine, "SELECT count(*) FROM vector_documents") == 1
    assert _scalar(engine, "SELECT count(*) FROM vector_records") == 2
    assert _scalar(engine, "SELECT count(*) FROM retrieval_coverage_snapshots") == 0
    assert _relation_exists(engine, physical)
    assert _scalar(engine, f"SELECT count(*) FROM {physical}") == 2
    assert _rows(engine, "SELECT index_table FROM vector_spaces")[0]["index_table"] == physical


def test_vector_space_key_and_token_columns_round_trip(
    seeded_vector_pg: tuple[Config, Engine, dict[str, Any]],
) -> None:
    """0016 stamps populated keys; 0017 drops only the token columns."""
    alembic_cfg, engine, _seeded = seeded_vector_pg
    with _MIGRATION_LOCK:
        command.downgrade(alembic_cfg, "0015_retrieval_alerts")
    assert "space_key" not in _columns(engine, "vector_spaces")
    assert "tokenizer_kind" not in _columns(engine, "vector_spaces")

    space_id = str(uuid.uuid4())
    name = f"pg-key-{uuid.uuid4().hex[:8]}"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO vector_spaces "
                "(id, name, provider, model, dim, metric, normalize, "
                " chunker_version, composer_version, index_table, status, "
                " created_at, updated_at) "
                "VALUES (:id, :name, 'openai', 'text-embedding-3-small', 384, "
                "        'cosine', true, '1', '1', NULL, 'building', now(), now())"
            ),
            {"id": space_id, "name": name},
        )

    with _MIGRATION_LOCK:
        command.upgrade(alembic_cfg, "head")

    expected = space_key("openai", "text-embedding-3-small", 384, True, None, None, "1", "1")
    stored = {
        str(row["id"]): str(row["space_key"])
        for row in _rows(engine, "SELECT id, space_key FROM vector_spaces")
    }
    assert stored[space_id] == expected
    assert stored["v1-chunk-vecs"] == space_key(
        "unassigned", "v1-model", 4, True, None, None, "1", "1"
    )
    for column in (
        "tokenizer_kind",
        "tokenizer_identifier",
        "tokenizer_revision",
        "tokenizer_artifact_sha256",
        "tokenizer_exact",
        "max_input_tokens",
        "chunk_max_tokens",
        "chunk_overlap_tokens",
        "chunk_max_chars",
    ):
        assert _columns(engine, "vector_spaces")[column]["is_nullable"] == "YES"
    for column in ("token_count", "token_start", "token_end"):
        assert _columns(engine, "vector_records")[column]["is_nullable"] == "YES"
    assert (
        _scalar(engine, "SELECT count(*) FROM vector_spaces WHERE tokenizer_kind IS NOT NULL") == 0
    )
    assert _scalar(engine, "SELECT count(*) FROM vector_records WHERE token_count IS NOT NULL") == 0

    with engine.connect() as conn:
        constraints = {
            str(row[0])
            for row in conn.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conname IN ("
                    "'ck_vector_spaces_tokenizer_group_all_or_none', "
                    "'ck_vector_records_token_fields_consistent')"
                )
            )
        }
    assert constraints == {
        "ck_vector_spaces_tokenizer_group_all_or_none",
        "ck_vector_records_token_fields_consistent",
    }

    with _MIGRATION_LOCK:
        command.downgrade(alembic_cfg, "0016_vector_space_stored_key")
    assert "tokenizer_kind" not in _columns(engine, "vector_spaces")
    assert "token_count" not in _columns(engine, "vector_records")
    assert (
        _scalar(
            engine,
            "SELECT space_key FROM vector_spaces WHERE id = :id",
            {"id": space_id},
        )
        == expected
    )

    with _MIGRATION_LOCK:
        command.upgrade(alembic_cfg, "head")

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        row = VectorSpace(
            id=str(uuid.uuid4()),
            name=f"pg-new-{uuid.uuid4().hex[:8]}",
            provider="openai",
            model="text-embedding-3-small",
            dim=4,
            normalize=True,
            chunker_version="1",
            composer_version="1",
            status="building",
        )
        session.add(row)
        session.commit()
        new_key = row.space_key
        new_id = row.id
    assert new_key == space_key("openai", "text-embedding-3-small", 4, True, None, None, "1", "1")
    assert (
        _scalar(
            engine,
            "SELECT space_key FROM vector_spaces WHERE id = :id",
            {"id": new_id},
        )
        == new_key
    )


def test_job_progress_detail_round_trip(migrated_pg: Engine) -> None:
    """0019 adds/drops the nullable JSON counters document on PostgreSQL."""
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option(
        "sqlalchemy.url", migrated_pg.url.render_as_string(hide_password=False)
    )
    assert _columns(migrated_pg, "jobs")["progress_detail"]["data_type"] == "json"
    assert _columns(migrated_pg, "jobs")["progress_detail"]["is_nullable"] == "YES"

    with migrated_pg.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO jobs (id, type, status, progress, progress_detail, created_at) "
                "VALUES (:id, 'VECTOR_REINDEX', 'running', 42, "
                '        \'{"phase": "embedding", "processed_documents": 2}\', now())'
            ),
            {"id": str(uuid.uuid4())},
        )
    assert _scalar(migrated_pg, "SELECT count(*) FROM jobs WHERE progress_detail IS NOT NULL") == 1

    with _MIGRATION_LOCK:
        command.downgrade(alembic_cfg, "0018_vector_record_token_windows")
    assert "progress_detail" not in _columns(migrated_pg, "jobs")

    with _MIGRATION_LOCK:
        command.upgrade(alembic_cfg, "head")
    assert "progress_detail" in _columns(migrated_pg, "jobs")


def test_persona_draft_and_limits_migration_round_trip() -> None:
    """0045 adds the per-persona draft table and contract-width columns."""
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        assert _relation_exists(engine, "ai_persona_drafts")
        assert _columns(engine, "ai_persona_drafts")["revision"]["is_nullable"] == "NO"
        assert _columns(engine, "ai_personas")["name"]["data_type"] == "character varying"
        command.downgrade(alembic_cfg, "0044_persona_media_tags")
        assert not _relation_exists(engine, "ai_persona_drafts")
        command.upgrade(alembic_cfg, "head")
        assert _relation_exists(engine, "ai_persona_drafts")


def test_study_evidence_migration_round_trip() -> None:
    """0047 adds canonical evidence, typed links and the operation ledger."""
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        for table in (
            "study_evidence",
            "chat_message_evidence",
            "note_evidence",
            "card_evidence",
            "operation_ledger",
        ):
            assert _relation_exists(engine, table)
        columns = _columns(engine, "study_evidence")
        assert columns["locator"]["data_type"] == "jsonb"
        assert columns["safe_label"]["is_nullable"] == "NO"
        assert _columns(engine, "chat_messages")["profile_id"]["is_nullable"] == "YES"
        assert _columns(engine, "operation_ledger")["request_mac_version"]["is_nullable"] == "NO"
        assert _columns(engine, "operation_ledger")["expires_at"]["is_nullable"] == "NO"
        for table in ("chat_message_evidence", "note_evidence", "card_evidence"):
            assert _columns(engine, table)["handle"]["is_nullable"] == "NO"
        with engine.connect() as conn:
            checks = {
                str(row[0])
                for row in conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conname IN ("
                        "'ck_study_evidence_evidence_kind_allowed', "
                        "'ck_study_evidence_reference_only_quote_null', "
                        "'ck_study_evidence_redacted_locator_null', "
                        "'ck_study_evidence_redacted_quote_null', "
                        "'ck_study_evidence_redacted_quote_mac_null', "
                        "'ck_operation_ledger_status_allowed', "
                        "'uq_chat_sessions_id_profile', "
                        "'fk_chat_messages_session_profile')"
                    )
                )
            }
        assert checks == {
            "ck_study_evidence_evidence_kind_allowed",
            "ck_study_evidence_reference_only_quote_null",
            "ck_study_evidence_redacted_locator_null",
            "ck_study_evidence_redacted_quote_null",
            "ck_study_evidence_redacted_quote_mac_null",
            "ck_operation_ledger_status_allowed",
            "uq_chat_sessions_id_profile",
            "fk_chat_messages_session_profile",
        }
        command.downgrade(alembic_cfg, "0045_persona_drafts_and_limits")
        for table in (
            "study_evidence",
            "chat_message_evidence",
            "note_evidence",
            "card_evidence",
            "operation_ledger",
        ):
            assert not _relation_exists(engine, table)
        assert "profile_id" not in _columns(engine, "chat_messages")
        command.upgrade(alembic_cfg, "head")
        assert _relation_exists(engine, "study_evidence")


def test_turn_metadata_and_ledger_migration_round_trip() -> None:
    """0048 adds turn metadata on chat messages and result_job_id on the ledger."""
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        message_columns = _columns(engine, "chat_messages")
        for column in ("turn_mode", "intent", "approved_provider_digest"):
            assert column in message_columns
            assert message_columns[column]["is_nullable"] == "YES"
        assert _columns(engine, "operation_ledger")["result_job_id"]["is_nullable"] == "YES"
        with engine.connect() as conn:
            checks = {
                str(row[0])
                for row in conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conname IN ("
                        "'ck_chat_messages_turn_mode_allowed', "
                        "'ck_chat_messages_intent_allowed')"
                    )
                )
            }
        assert checks == {
            "ck_chat_messages_turn_mode_allowed",
            "ck_chat_messages_intent_allowed",
        }
        command.downgrade(alembic_cfg, "0047_study_evidence")
        downgraded = _columns(engine, "chat_messages")
        assert "turn_mode" not in downgraded
        assert "intent" not in downgraded
        assert "approved_provider_digest" not in downgraded
        assert "result_job_id" not in _columns(engine, "operation_ledger")
        assert _relation_exists(engine, "study_evidence")
        command.upgrade(alembic_cfg, "head")
        assert "turn_mode" in _columns(engine, "chat_messages")


def test_study_evidence_locator_json_null_migration_and_retention() -> None:
    """0049 backfills JSON-null locators; retention clears runtime legacy rows to SQL NULL."""
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "0048_turn_metadata_and_ledger")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            user = User(
                email=f"legacy-locator-{uuid.uuid4().hex[:8]}@test.local",
                password_hash=None,
            )
            session.add(user)
            session.flush()
            profile = Profile(user_id=user.id, name="Legacy locator", is_default=True)
            session.add(profile)
            session.flush()
            profile_id = profile.id
            reference_id = str(uuid.uuid4())
            redacted_id = str(uuid.uuid4())
            insert_legacy = text(
                "INSERT INTO study_evidence "
                "(id, profile_id, evidence_kind, safe_label, retention, quote, "
                " locator_schema_version, created_via, created_at) "
                "VALUES (:id, :profile_id, 'paste', :safe_label, 'excerpt', 'kept', "
                " 1, 'study_ui', now())"
            )
            for evidence_id, label in (
                (reference_id, "Legacy JSON null reference"),
                (redacted_id, "Legacy JSON null redacted"),
            ):
                session.execute(
                    insert_legacy,
                    {
                        "id": uuid.UUID(evidence_id),
                        "profile_id": uuid.UUID(profile_id),
                        "safe_label": label,
                    },
                )
            session.commit()
        with engine.begin() as conn:
            for evidence_id in (reference_id, redacted_id):
                conn.execute(
                    text("UPDATE study_evidence SET locator = 'null'::jsonb WHERE id = :id"),
                    {"id": evidence_id},
                )
            assert (
                conn.execute(
                    text(
                        "SELECT count(*) FROM study_evidence "
                        "WHERE locator IS NOT NULL AND jsonb_typeof(locator) = 'null'"
                    )
                ).scalar()
                == 2
            )
        command.upgrade(alembic_cfg, "head")
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM study_evidence WHERE id IN (:a, :b) AND locator IS NULL",
                {"a": reference_id, "b": redacted_id},
            )
            == 2
        )
        command.downgrade(alembic_cfg, "0048_turn_metadata_and_ledger")
        command.upgrade(alembic_cfg, "head")
        with engine.begin() as conn:
            for evidence_id in (reference_id, redacted_id):
                conn.execute(
                    text("UPDATE study_evidence SET locator = 'null'::jsonb WHERE id = :id"),
                    {"id": evidence_id},
                )
        with factory() as session:
            update_evidence_retention(
                session,
                profile_id=profile_id,
                evidence_id=reference_id,
                retention="reference_only",
            )
            session.commit()
            update_evidence_retention(
                session,
                profile_id=profile_id,
                evidence_id=redacted_id,
                retention="redacted",
                client_operation_id="pg-legacy-json-null-op",
            )
            session.commit()
        with engine.connect() as conn:
            rows = {
                str(row[0]): (row[1], bool(row[2]))
                for row in conn.execute(
                    text(
                        "SELECT id, retention, locator IS NULL FROM study_evidence "
                        "WHERE id IN (:a, :b)"
                    ),
                    {"a": reference_id, "b": redacted_id},
                )
            }
        assert rows[str(reference_id)] == ("reference_only", True)
        assert rows[str(redacted_id)] == ("redacted", True)
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM operation_ledger "
                "WHERE client_operation_id = 'pg-legacy-json-null-op' "
                "AND action = 'evidence.retention.update' AND result_kind = 'evidence'",
            )
            == 1
        )


def test_study_evidence_links_reject_cross_profile_rows() -> None:
    """PostgreSQL twin: composite profile-scoped FKs reject cross-profile rows."""
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            user = User(email="evidence-pg@test.local", password_hash=None)
            session.add(user)
            session.flush()
            profile_a = Profile(user_id=user.id, name="A", is_default=True)
            profile_b = Profile(user_id=user.id, name="B")
            session.add_all([profile_a, profile_b])
            session.flush()
            chat_session = ChatSession(profile_id=profile_a.id, title="t")
            session.add(chat_session)
            session.flush()
            profile_a_id = profile_a.id
            profile_b_id = profile_b.id
            chat_session_id = chat_session.id
            session.commit()

            with pytest.raises(IntegrityError):
                session.add(
                    ChatMessage(
                        session_id=chat_session_id,
                        profile_id=profile_b_id,
                        role="user",
                        blocks=[{"type": "text", "md": "wrong profile"}],
                    )
                )
                session.commit()
            session.rollback()

            message = ChatMessage(
                session_id=chat_session_id,
                profile_id=profile_a_id,
                role="user",
                blocks=[{"type": "text", "md": "hi"}],
            )
            evidence_a = StudyEvidence(
                profile_id=profile_a_id,
                evidence_kind="paste",
                safe_label="A",
                quote="A",
            )
            evidence_b = StudyEvidence(
                profile_id=profile_b_id,
                evidence_kind="paste",
                safe_label="B",
                quote="B",
            )
            session.add_all([message, evidence_a, evidence_b])
            session.commit()
            message_id = message.id
            evidence_a_id = evidence_a.id
            evidence_b_id = evidence_b.id

            with pytest.raises(IntegrityError):
                session.add(
                    ChatMessageEvidence(
                        profile_id=profile_a_id,
                        message_id=message_id,
                        evidence_id=evidence_b_id,
                        ordinal=0,
                        handle="e0",
                    )
                )
                session.commit()
            session.rollback()
            session.add(
                ChatMessageEvidence(
                    profile_id=profile_a_id,
                    message_id=message_id,
                    evidence_id=evidence_a_id,
                    ordinal=0,
                    handle="e0",
                )
            )
            session.commit()
            assert _scalar(engine, "SELECT count(*) FROM chat_message_evidence") == 1


def test_evidence_sweep_lock_ordering_on_postgres() -> None:
    """PostgreSQL twin: FOR UPDATE sweep vs FOR KEY SHARE link insert."""
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            user = User(
                email=f"evidence-race-{uuid.uuid4().hex[:8]}@test.local",
                password_hash=None,
            )
            session.add(user)
            session.flush()
            profile = Profile(user_id=user.id, name="Default", is_default=True)
            session.add(profile)
            session.flush()
            course = Course(profile_id=profile.id, title="PG evidence sweep")
            session.add(course)
            session.flush()
            note_one = Note(
                profile_id=profile.id,
                course_id=course.id,
                title="Link first",
                body=[{"type": "text", "md": "Body"}],
            )
            evidence_one = StudyEvidence(
                profile_id=profile.id,
                evidence_kind="paste",
                safe_label="Link first evidence",
                retention="excerpt",
                quote="PG link first quote",
                locator_schema_version=1,
                created_via="study_ui",
            )
            session.add_all([note_one, evidence_one])
            session.commit()
            profile_id = profile.id
            course_id = course.id
            note_one_id = note_one.id
            evidence_one_id = evidence_one.id

        ready = threading.Event()
        proceed = threading.Event()
        link_errors: list[Exception] = []

        def hold_link_transaction() -> None:
            try:
                with factory() as db:
                    link_note_evidence(
                        db,
                        profile_id=profile_id,
                        note_id=note_one_id,
                        evidence_ids=[evidence_one_id],
                    )
                    ready.set()
                    assert proceed.wait(15)
                    db.commit()
            except Exception as error:  # surfaced by assertion below
                link_errors.append(error)
                ready.set()

        link_thread = threading.Thread(target=hold_link_transaction)
        link_thread.start()
        assert ready.wait(15)
        sweep_result: dict[str, int] = {}

        def sweep_while_link_open() -> None:
            with factory() as db:
                sweep_result["deleted"] = purge_orphan_evidence(
                    db, profile_id=profile_id, grace_seconds=0
                )
                db.commit()

        sweep_thread = threading.Thread(target=sweep_while_link_open)
        sweep_thread.start()
        time.sleep(0.5)
        assert sweep_thread.is_alive()
        proceed.set()
        link_thread.join(timeout=20)
        sweep_thread.join(timeout=20)
        assert not link_thread.is_alive()
        assert not sweep_thread.is_alive()
        assert link_errors == []
        assert sweep_result["deleted"] == 0
        with factory() as db:
            assert db.get(StudyEvidence, evidence_one_id) is not None
            links = list(
                db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_one_id))
            )
            assert [link.evidence_id for link in links] == [evidence_one_id]

        with factory() as session:
            note_two = Note(
                profile_id=profile_id,
                course_id=course_id,
                title="Sweep first",
                body=[{"type": "text", "md": "Body"}],
            )
            evidence_two = StudyEvidence(
                profile_id=profile_id,
                evidence_kind="paste",
                safe_label="Sweep first evidence",
                retention="excerpt",
                quote="PG sweep first quote",
                locator_schema_version=1,
                created_via="study_ui",
            )
            session.add_all([note_two, evidence_two])
            session.commit()
            note_two_id = note_two.id
            evidence_two_id = evidence_two.id

        link_result: dict[str, str] = {}

        def link_after_sweep_lock() -> None:
            with factory() as db:
                try:
                    link_note_evidence(
                        db,
                        profile_id=profile_id,
                        note_id=note_two_id,
                        evidence_ids=[evidence_two_id],
                    )
                    db.commit()
                    link_result["status"] = "linked"
                except EvidenceNotFound:
                    db.rollback()
                    link_result["status"] = "not_found"

        with factory() as sweep_db:
            acquire_trash_evidence_lock(sweep_db, timeout_ms=TRASH_EVIDENCE_LOCK_TIMEOUT_MS)
            locked = sweep_db.scalar(
                select(StudyEvidence).where(StudyEvidence.id == evidence_two_id).with_for_update()
            )
            assert locked is not None
            link_thread_two = threading.Thread(target=link_after_sweep_lock)
            link_thread_two.start()
            time.sleep(0.5)
            assert link_thread_two.is_alive()
            sweep_db.execute(delete(StudyEvidence).where(StudyEvidence.id == evidence_two_id))
            sweep_db.commit()
            link_thread_two.join(timeout=20)
            assert not link_thread_two.is_alive()
        assert link_result["status"] == "not_found"
        with factory() as db:
            assert db.get(StudyEvidence, evidence_two_id) is None
            assert (
                list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_two_id)))
                == []
            )


def _seed_profile_pg(engine: Engine, *, prefix: str = "pg") -> tuple[str, str]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        user = User(email=f"{prefix}-{uuid.uuid4().hex[:8]}@test.local", password_hash=None)
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, name="Default", is_default=True)
        session.add(profile)
        session.commit()
        return str(user.id), str(profile.id)


def _seed_evidence_pg(
    session: Any,
    *,
    profile_id: str,
    label: str,
    created_at: datetime | None = None,
) -> StudyEvidence:
    row = StudyEvidence(
        profile_id=profile_id,
        evidence_kind="paste",
        safe_label=label,
        retention="excerpt",
        quote=f"{label} quote",
        locator_schema_version=1,
        created_via="study_ui",
        **({"created_at": created_at} if created_at is not None else {}),
    )
    session.add(row)
    session.flush()
    return row


def test_migration_0050_backfills_prev_head_rows_and_round_trip_postgres() -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "0049_normalize_evidence_locator")
        assert "expires_at" not in _columns(engine, "operation_ledger")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-0050")
        old_created = datetime.now(UTC) - timedelta(days=10)
        recent_created = datetime.now(UTC) - timedelta(days=1)
        with engine.begin() as conn:
            insert_ledger = text(
                "INSERT INTO operation_ledger "
                "(id, profile_id, action, client_operation_id, request_digest, status, "
                " result_kind, result_id, created_at) "
                "VALUES (:id, :profile_id, 'evidence.create', :client_operation_id, "
                " :request_digest, 'completed', 'evidence', :result_id, :created_at)"
            )
            for op_id, created_at in (
                ("pg-legacy-old-op", old_created),
                ("pg-legacy-recent-op", recent_created),
            ):
                conn.execute(
                    insert_ledger,
                    {
                        "id": uuid.uuid4(),
                        "profile_id": uuid.UUID(profile_id),
                        "client_operation_id": op_id,
                        "request_digest": "0" * 64,
                        "result_id": uuid.uuid4(),
                        "created_at": created_at,
                    },
                )
            conn.execute(
                insert_ledger,
                [
                    {
                        "id": uuid.uuid4(),
                        "profile_id": uuid.UUID(profile_id),
                        "client_operation_id": f"pg-legacy-filler-{index:03d}",
                        "request_digest": "0" * 64,
                        "result_id": uuid.uuid4(),
                        "created_at": recent_created + timedelta(seconds=index),
                    }
                    for index in range(500)
                ],
            )
        command.upgrade(alembic_cfg, "head")
        assert _columns(engine, "operation_ledger")["expires_at"]["is_nullable"] == "NO"
        rows = _rows(
            engine,
            "SELECT client_operation_id, created_at, expires_at FROM operation_ledger",
        )
        assert len(rows) == 502
        by_id = {str(row["client_operation_id"]): row for row in rows}
        for row in rows:
            created = row["created_at"]
            expires = row["expires_at"]
            assert isinstance(created, datetime) and isinstance(expires, datetime)
            assert expires - created == timedelta(days=7)
        for op_id in ("pg-legacy-old-op", "pg-legacy-recent-op"):
            created = by_id[op_id]["created_at"]
            expires = by_id[op_id]["expires_at"]
            assert isinstance(created, datetime) and isinstance(expires, datetime)
            assert expires - created == timedelta(days=7)
        assert by_id["pg-legacy-old-op"]["expires_at"] < datetime.now(UTC)
        assert by_id["pg-legacy-recent-op"]["expires_at"] > datetime.now(UTC)
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_indexes "
                "WHERE indexname = 'ix_operation_ledger_expires_at'",
            )
            == 1
        )
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO operation_ledger "
                    "(id, profile_id, action, client_operation_id, request_digest, status, "
                    " result_kind, result_id, created_at) "
                    "VALUES (:id, :profile_id, 'evidence.create', 'missing-expiry', "
                    " :request_digest, 'completed', 'evidence', :result_id, :created_at)"
                ),
                {
                    "id": uuid.uuid4(),
                    "profile_id": uuid.UUID(profile_id),
                    "request_digest": "0" * 64,
                    "result_id": uuid.uuid4(),
                    "created_at": recent_created,
                },
            )
        command.downgrade(alembic_cfg, "0049_normalize_evidence_locator")
        assert "expires_at" not in _columns(engine, "operation_ledger")
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_indexes "
                "WHERE indexname = 'ix_operation_ledger_expires_at'",
            )
            == 0
        )
        command.upgrade(alembic_cfg, "head")
        assert "expires_at" in _columns(engine, "operation_ledger")


def test_evidence_sweep_advisory_lock_runs_under_dml_only_role() -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-dml")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            orphan = _seed_evidence_pg(session, profile_id=profile_id, label="DML role orphan")
            orphan_id = orphan.id
            session.commit()
        role = f"sa_dml_{uuid.uuid4().hex[:8]}"
        with engine.begin() as conn:
            conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
        try:
            with engine.begin() as conn:
                conn.execute(text(f'GRANT USAGE ON SCHEMA public TO "{role}"'))
                conn.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
                        f'TO "{role}"'
                    )
                )
                conn.execute(
                    text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"')
                )
            assert (
                _scalar(
                    engine,
                    "SELECT tableowner FROM pg_tables "
                    "WHERE schemaname = 'public' AND tablename = 'deleted_items'",
                )
                != role
            )
            with factory() as db:
                db.execute(text(f'SET ROLE "{role}"'))
                assert db.scalar(text("SELECT current_user")) == role
                assert db.scalar(
                    text("SELECT has_table_privilege(current_user, 'deleted_items', 'UPDATE')")
                )
                assert db.scalar(
                    text("SELECT has_table_privilege(current_user, 'deleted_items', 'SELECT')")
                )
                assert purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 1
                item_id = trash.persist(
                    db,
                    "node",
                    "DML role snapshot",
                    profile_id,
                    {"nodes": []},
                )
                db.commit()
                assert item_id
                assert db.get(StudyEvidence, orphan_id) is None
        finally:
            with engine.begin() as conn:
                conn.execute(text(f'DROP OWNED BY "{role}"'))
                conn.execute(text(f'DROP ROLE "{role}"'))


def test_evidence_sweep_lock_timeout_fails_closed_without_deletions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeOrig(Exception):
        def __init__(self, *, sqlstate: str) -> None:
            super().__init__("timeout")
            self.sqlstate = sqlstate

    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-timeout")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            orphan = _seed_evidence_pg(session, profile_id=profile_id, label="Timeout orphan")
            orphan_id = orphan.id
            session.commit()
        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text("SELECT pg_advisory_xact_lock(:key1, :key2)"),
                {"key1": TRASH_EVIDENCE_LOCK_KEY_1, "key2": TRASH_EVIDENCE_LOCK_KEY_2},
            )
            monkeypatch.setattr(evidence_service, "TRASH_EVIDENCE_LOCK_TIMEOUT_MS", 100)
            started = time.monotonic()
            with factory() as session, pytest.raises(TrashLockTimeout):
                purge_orphan_evidence(session, profile_id=profile_id, grace_seconds=0)
            assert time.monotonic() - started < 5
            with factory() as session:
                assert session.get(StudyEvidence, orphan_id) is not None
        finally:
            transaction.rollback()
            holder.close()
        monkeypatch.setattr(
            evidence_service,
            "collect_trash_referenced_evidence_ids",
            lambda session, *, profile_id=None: (_ for _ in ()).throw(
                OperationalError("SELECT 1", {}, _FakeOrig(sqlstate="57014"))
            ),
        )
        with factory() as session, pytest.raises(TrashLockTimeout):
            purge_orphan_evidence(session, profile_id=profile_id, grace_seconds=0)
        with factory() as session:
            assert session.get(StudyEvidence, orphan_id) is not None


def test_trash_writer_lock_timeout_maps_to_trash_busy_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-writer-timeout")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        holder = engine.connect()
        transaction = holder.begin()
        try:
            holder.execute(
                text("SELECT pg_advisory_xact_lock(:key1, :key2)"),
                {"key1": TRASH_EVIDENCE_LOCK_KEY_1, "key2": TRASH_EVIDENCE_LOCK_KEY_2},
            )
            monkeypatch.setattr(trash, "TRASH_EVIDENCE_WRITER_LOCK_TIMEOUT_MS", 100)
            started = time.monotonic()
            with factory() as session, pytest.raises(TrashBusyError):
                trash.persist(session, "node", "Busy PG writer", profile_id, {"nodes": []})
            assert time.monotonic() - started < 5
        finally:
            transaction.rollback()
            holder.close()
        with factory() as session:
            item_id = trash.persist(
                session, "node", "Released PG writer", profile_id, {"nodes": []}
            )
            session.commit()
            assert item_id


def test_evidence_sweep_isolates_unreadable_snapshot_per_profile_postgres() -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_a, profile_a = _seed_profile_pg(engine, prefix="pg-isolate-a")
        _user_b, profile_b = _seed_profile_pg(engine, prefix="pg-isolate-b")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        old = datetime.now(UTC) - timedelta(hours=2)
        now = datetime.now(UTC)
        with factory() as session:
            orphan_a = _seed_evidence_pg(
                session, profile_id=profile_a, label="PG bad snapshot orphan A", created_at=old
            )
            orphan_b = _seed_evidence_pg(
                session, profile_id=profile_b, label="PG sweepable orphan B", created_at=old
            )
            orphan_a_id, orphan_b_id = orphan_a.id, orphan_b.id
            session.add(
                DeletedItem(
                    profile_id=profile_a,
                    entity_type="note",
                    title="PG malformed snapshot",
                    payload={"tables": "bad"},
                    deleted_at=now,
                    purge_after=now + timedelta(days=1),
                )
            )
            session.commit()
        assert run_orphan_evidence_sweep(factory, grace_seconds=0) == 1
        with factory() as session:
            assert session.get(StudyEvidence, orphan_a_id) is not None
            assert session.get(StudyEvidence, orphan_b_id) is None


def test_trash_evidence_lock_reacquires_each_transaction_on_same_session() -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            acquire_trash_evidence_lock(session, timeout_ms=1234)
            assert session.execute(text("SHOW lock_timeout")).scalar_one() == "1234ms"
            with engine.connect() as other:
                assert (
                    other.execute(
                        text("SELECT pg_try_advisory_xact_lock(:key1, :key2)"),
                        {"key1": TRASH_EVIDENCE_LOCK_KEY_1, "key2": TRASH_EVIDENCE_LOCK_KEY_2},
                    ).scalar_one()
                    is False
                )
                other.rollback()
            session.commit()

            acquire_trash_evidence_lock(session, timeout_ms=4321)
            assert session.execute(text("SHOW lock_timeout")).scalar_one() == "4321ms"
            with engine.connect() as other:
                assert (
                    other.execute(
                        text("SELECT pg_try_advisory_xact_lock(:key1, :key2)"),
                        {"key1": TRASH_EVIDENCE_LOCK_KEY_1, "key2": TRASH_EVIDENCE_LOCK_KEY_2},
                    ).scalar_one()
                    is False
                )
                other.rollback()
            session.commit()


def _seed_note_evidence_pg(engine: Engine, *, prefix: str) -> dict[str, Any]:
    _user_id, profile_id = _seed_profile_pg(engine, prefix=prefix)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        course = Course(profile_id=profile_id, title="PG trash lock")
        session.add(course)
        session.flush()
        note = Note(
            profile_id=profile_id,
            course_id=course.id,
            title="PG trash lock note",
            body=[{"type": "text", "md": "Body"}],
        )
        session.add(note)
        session.flush()
        evidence = _seed_evidence_pg(session, profile_id=profile_id, label="PG lock evidence")
        session.flush()
        link_note_evidence(
            session,
            profile_id=profile_id,
            note_id=note.id,
            evidence_ids=[evidence.id],
        )
        session.commit()
        return {
            "profile_id": profile_id,
            "course_id": course.id,
            "note_id": note.id,
            "evidence_id": evidence.id,
        }


def test_trash_snapshot_vs_sweep_no_deadlock_on_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        seeded = _seed_note_evidence_pg(engine, prefix="pg-snap-deadlock")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        monkeypatch.setattr(evidence_service, "TRASH_EVIDENCE_LOCK_TIMEOUT_MS", 100)
        original_serialize = trash._serialize
        entered = threading.Event()
        release = threading.Event()

        def blocking_serialize(
            session: Any, entity_type: str, root_id: str, profile_id: str
        ) -> dict[str, Any]:
            entered.set()
            assert release.wait(15)
            return original_serialize(session, entity_type, root_id, profile_id)

        monkeypatch.setattr(trash, "_serialize", blocking_serialize)
        snapshot_result: dict[str, Any] = {}

        def take_snapshot() -> None:
            try:
                with factory() as db:
                    snapshot_result["id"] = trash.snapshot(
                        db,
                        "note",
                        seeded["note_id"],
                        "PG snapshot",
                        seeded["profile_id"],
                    )
                    db.commit()
            except Exception as error:  # surfaced by assertion below
                snapshot_result["error"] = repr(error)

        snapshot_thread = threading.Thread(target=take_snapshot)
        snapshot_thread.start()
        assert entered.wait(15)
        sweep_result: dict[str, Any] = {}

        def sweep_while_snapshot_held() -> None:
            try:
                with factory() as db:
                    sweep_result["deleted"] = purge_orphan_evidence(
                        db,
                        profile_id=seeded["profile_id"],
                        grace_seconds=0,
                    )
                    db.commit()
            except TrashLockTimeout:
                sweep_result["timeout"] = True
            except Exception as error:  # surfaced by assertion below
                sweep_result["error"] = repr(error)

        sweep_thread = threading.Thread(target=sweep_while_snapshot_held)
        sweep_thread.start()
        sweep_thread.join(timeout=20)
        assert not sweep_thread.is_alive()
        release.set()
        snapshot_thread.join(timeout=20)
        assert not snapshot_thread.is_alive()
        assert "error" not in snapshot_result
        assert snapshot_result.get("id")
        assert "error" not in sweep_result
        assert sweep_result.get("timeout") is True or sweep_result.get("deleted") == 0
        with factory() as db:
            assert db.get(StudyEvidence, seeded["evidence_id"]) is not None
            assert db.get(DeletedItem, snapshot_result["id"]) is not None
        with factory() as db:
            assert purge_orphan_evidence(db, profile_id=seeded["profile_id"], grace_seconds=0) == 0
            db.commit()
            assert db.get(StudyEvidence, seeded["evidence_id"]) is not None


def test_trash_restore_vs_sweep_no_deadlock_on_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        seeded = _seed_note_evidence_pg(engine, prefix="pg-restore-deadlock")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as db:
            item_id = trash.snapshot(
                db,
                "note",
                seeded["note_id"],
                "PG restore snapshot",
                seeded["profile_id"],
            )
            db.commit()
            note = db.get(Note, seeded["note_id"])
            assert note is not None
            db.delete(note)
            db.commit()
        monkeypatch.setattr(evidence_service, "TRASH_EVIDENCE_LOCK_TIMEOUT_MS", 100)
        original_validate = trash._validate_snapshot_evidence_links
        entered = threading.Event()
        release = threading.Event()

        def blocking_validate(session: Any, payload: dict[str, Any], profile_id: str) -> None:
            entered.set()
            assert release.wait(15)
            original_validate(session, payload, profile_id)

        monkeypatch.setattr(trash, "_validate_snapshot_evidence_links", blocking_validate)
        restore_result: dict[str, Any] = {}

        def restore_item() -> None:
            try:
                with factory() as db:
                    item = db.get(DeletedItem, item_id)
                    assert item is not None
                    restore_result["entity_type"] = trash.restore(db, item)
                    db.commit()
            except Exception as error:  # surfaced by assertion below
                restore_result["error"] = repr(error)

        restore_thread = threading.Thread(target=restore_item)
        restore_thread.start()
        assert entered.wait(15)
        sweep_result: dict[str, Any] = {}

        def sweep_while_restore_held() -> None:
            try:
                with factory() as db:
                    sweep_result["deleted"] = purge_orphan_evidence(
                        db,
                        profile_id=seeded["profile_id"],
                        grace_seconds=0,
                    )
                    db.commit()
            except TrashLockTimeout:
                sweep_result["timeout"] = True
            except Exception as error:  # surfaced by assertion below
                sweep_result["error"] = repr(error)

        sweep_thread = threading.Thread(target=sweep_while_restore_held)
        sweep_thread.start()
        sweep_thread.join(timeout=20)
        assert not sweep_thread.is_alive()
        release.set()
        restore_thread.join(timeout=20)
        assert not restore_thread.is_alive()
        assert "error" not in restore_result
        assert restore_result.get("entity_type") == "note"
        assert "error" not in sweep_result
        assert sweep_result.get("timeout") is True or sweep_result.get("deleted") == 0
        with factory() as db:
            assert db.get(StudyEvidence, seeded["evidence_id"]) is not None
            assert db.get(Note, seeded["note_id"]) is not None
            links = list(
                db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == seeded["note_id"]))
            )
            assert [link.evidence_id for link in links] == [seeded["evidence_id"]]


def test_mac_rotation_census_queries_cover_ledger_evidence_and_trash_payloads_postgres() -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-census")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        now = datetime.now(UTC)
        with factory() as session:
            for index, version in enumerate(("v1", "v1", "v2")):
                session.add(
                    OperationLedger(
                        profile_id=profile_id,
                        action="evidence.create",
                        client_operation_id=f"pg-census-op-{index}",
                        request_digest="0" * 64,
                        request_mac_version=version,
                        status="completed",
                        result_kind="evidence",
                        result_id=str(uuid.uuid4()),
                        expires_at=now + timedelta(days=7),
                    )
                )
            for version in ("v1", "v1", "v2"):
                session.add(
                    StudyEvidence(
                        profile_id=profile_id,
                        evidence_kind="paste",
                        safe_label=f"PG census {version}",
                        retention="excerpt",
                        quote="Census quote",
                        quote_mac="0" * 64,
                        mac_key_version=version,
                        locator_schema_version=1,
                        created_via="study_ui",
                    )
                )
            session.add(
                StudyEvidence(
                    profile_id=profile_id,
                    evidence_kind="paste",
                    safe_label="PG census null",
                    retention="excerpt",
                    quote="No mac",
                    quote_mac=None,
                    mac_key_version=None,
                    locator_schema_version=1,
                    created_via="study_ui",
                )
            )
            session.add_all(
                [
                    DeletedItem(
                        profile_id=profile_id,
                        entity_type="note",
                        title="PG census active",
                        payload={
                            "tables": {},
                            "evidence_rows": [
                                {
                                    "id": str(uuid.uuid4()),
                                    "profile_id": profile_id,
                                    "mac_key_version": "v1",
                                },
                                {
                                    "id": str(uuid.uuid4()),
                                    "profile_id": profile_id,
                                    "mac_key_version": "v2",
                                },
                            ],
                        },
                        deleted_at=now,
                        purge_after=now + timedelta(days=7),
                    ),
                    DeletedItem(
                        profile_id=profile_id,
                        entity_type="note",
                        title="PG census non-array",
                        payload={"tables": {}, "evidence_rows": "not-an-array"},
                        deleted_at=now,
                        purge_after=now + timedelta(days=7),
                    ),
                    DeletedItem(
                        profile_id=profile_id,
                        entity_type="node",
                        title="PG census missing",
                        payload={"nodes": []},
                        deleted_at=now,
                        purge_after=now + timedelta(days=7),
                    ),
                    DeletedItem(
                        profile_id=profile_id,
                        entity_type="note",
                        title="PG census expired",
                        payload={
                            "tables": {},
                            "evidence_rows": [
                                {
                                    "id": str(uuid.uuid4()),
                                    "profile_id": profile_id,
                                    "mac_key_version": "v1",
                                }
                            ],
                        },
                        deleted_at=now - timedelta(days=10),
                        purge_after=now - timedelta(days=1),
                    ),
                ]
            )
            session.commit()
        with engine.connect() as conn:
            ledger_counts = {
                str(row[0]): int(row[1])
                for row in conn.execute(
                    text(
                        "SELECT request_mac_version, count(*) FROM operation_ledger "
                        "GROUP BY request_mac_version"
                    )
                )
            }
            evidence_counts = {
                str(row[0]): int(row[1])
                for row in conn.execute(
                    text(
                        "SELECT mac_key_version, count(*) FROM study_evidence "
                        "WHERE mac_key_version IS NOT NULL GROUP BY mac_key_version"
                    )
                )
            }
            trash_counts = {
                str(row[0]): int(row[1])
                for row in conn.execute(
                    text(
                        "SELECT v, count(*) FROM deleted_items, LATERAL json_array_elements("
                        "CASE WHEN json_typeof(payload->'evidence_rows') = 'array' "
                        "THEN payload->'evidence_rows' ELSE '[]'::json END) r, "
                        "LATERAL (SELECT r->>'mac_key_version' AS v) s "
                        "WHERE purge_after > now() AND v IS NOT NULL GROUP BY v"
                    )
                )
            }
        assert ledger_counts == {"v1": 2, "v2": 1}
        assert evidence_counts == {"v1": 2, "v2": 1}
        assert trash_counts == {"v1": 1, "v2": 1}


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


def _rotate_mac_config_pg(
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


def test_mac_ring_previous_version_replay_service_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    originals = _capture_mac_slots()
    try:
        with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
            command.upgrade(alembic_cfg, "head")
            _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-mac-replay")
            factory = sessionmaker(bind=engine, expire_on_commit=False)
            text_value = "PG rotating ledger replay proof"
            label = "PG MAC replay"
            client_operation_id = "pg-mac-replay-op"
            with factory() as session:
                created = create_paste_evidence(
                    session,
                    profile_id=profile_id,
                    text=text_value,
                    label=label,
                    client_operation_id=client_operation_id,
                )
                session.commit()
                original_id = created.id
            evidence_service.reset_request_mac_key_cache()
            _rotate_mac_config_pg(monkeypatch, active="v2", previous="v1")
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
                assert replay.id == original_id
            with factory() as session:
                rows = list(session.scalars(select(StudyEvidence)))
                assert [row.id for row in rows] == [original_id]
                ledgers = list(session.scalars(select(OperationLedger)))
                assert len(ledgers) == 1
                ledger = ledgers[0]
                assert ledger.result_id == original_id
                assert ledger.request_mac_version == "v1"
                assert ledger.action == "evidence.create"
            assert secret_store.get_secret("evidence:request-mac:v2") is None
            assert secret_store.get_secret("evidence:quote-mac:v2") is None
    finally:
        _restore_mac_slots(originals)


def test_mac_ring_previous_version_verifies_after_trash_snapshot_restore_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    originals = _capture_mac_slots()
    try:
        with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
            command.upgrade(alembic_cfg, "head")
            _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-mac-trash")
            factory = sessionmaker(bind=engine, expire_on_commit=False)
            with factory() as session:
                course = Course(profile_id=profile_id, title="PG trash MAC course")
                session.add(course)
                session.flush()
                note = Note(
                    profile_id=profile_id,
                    course_id=course.id,
                    title="PG trash MAC note",
                    body=[{"type": "text", "md": "Body"}],
                )
                session.add(note)
                session.flush()
                evidence = create_paste_evidence(
                    session,
                    profile_id=profile_id,
                    text="PG trash MAC quote proof",
                    label="PG trash MAC",
                )
                link_note_evidence(
                    session,
                    profile_id=profile_id,
                    note_id=note.id,
                    evidence_ids=[evidence.id],
                )
                item_id = trash.snapshot(
                    session,
                    "note",
                    note.id,
                    "PG trash MAC snapshot",
                    profile_id,
                )
                session.commit()
                evidence_id = evidence.id
                note_id = note.id
                quote = evidence.quote or ""
                quote_mac = evidence.quote_mac
                version = evidence.mac_key_version
                assert quote_mac is not None
                assert version == "v1"
            with factory() as session:
                item = session.get(DeletedItem, item_id)
                assert item is not None
                embedded = item.payload["evidence_rows"]
                assert any(
                    row["id"] == evidence_id and row["mac_key_version"] == "v1" for row in embedded
                )
                session.execute(delete(NoteEvidence).where(NoteEvidence.note_id == note_id))
                note_row = session.get(Note, note_id)
                assert note_row is not None
                session.delete(note_row)
                evidence_row = session.get(StudyEvidence, evidence_id)
                assert evidence_row is not None
                session.delete(evidence_row)
                session.commit()
                assert session.get(StudyEvidence, evidence_id) is None
            _rotate_mac_config_pg(monkeypatch, active="v2", previous="v1")
            assert secret_store.get_secret("evidence:quote-mac:v2") is None
            with factory() as session:
                item = session.get(DeletedItem, item_id)
                assert item is not None
                assert trash.restore(session, item) == "note"
                session.commit()
            with factory() as session:
                assert session.get(Note, note_id) is not None
                restored = session.get(StudyEvidence, evidence_id)
                assert restored is not None
                assert restored.quote == quote
                assert restored.quote_mac == quote_mac
                assert restored.mac_key_version == "v1"
                assert verify_quote_text(quote, restored.quote_mac or "", "v1") is True
                assert verify_quote_text(quote, quote_mac, "v9") is False
                assert verify_quote_text(quote, "0" * 64, "v1") is False
                assert verify_quote_text(quote + " tampered", quote_mac, "v1") is False
            assert secret_store.get_secret("evidence:quote-mac:v2") is None
            assert secret_store.get_secret("evidence:request-mac:v2") is None
    finally:
        _restore_mac_slots(originals)


def test_orphan_sweep_elapsed_deadline_stops_between_batches_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-sweep-deadline")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        old = datetime.now(UTC) - timedelta(hours=2)
        with factory() as session:
            orphan_ids: list[str] = []
            for index in range(5):
                row = _seed_evidence_pg(
                    session,
                    profile_id=profile_id,
                    label=f"PG deadline orphan {index}",
                    created_at=old,
                )
                orphan_ids.append(row.id)
            session.commit()
        timeouts: list[int] = []

        def _capture_timeout(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            del conn, cursor, parameters, context, executemany
            if "SET LOCAL statement_timeout" in statement:
                milliseconds = statement.split("'")[1]
                assert milliseconds.endswith("ms")
                timeouts.append(int(milliseconds.removesuffix("ms")))

        event.listen(engine, "before_cursor_execute", _capture_timeout)
        clock = {"now": 0.0}

        def _fake_monotonic() -> float:
            value = clock["now"]
            clock["now"] += 2.0
            return value

        monkeypatch.setattr(evidence_service, "_monotonic", _fake_monotonic)
        budget_ms = evidence_service.EVIDENCE_ORPHAN_SWEEP_LOCK_DEADLINE_MS
        try:
            with factory() as session:
                deleted = purge_orphan_evidence(
                    session,
                    profile_id=profile_id,
                    batch_size=1,
                    grace_seconds=0,
                )
                session.commit()
        finally:
            event.remove(engine, "before_cursor_execute", _capture_timeout)
        assert deleted == 2
        assert 0 < deleted < len(orphan_ids)
        assert deleted <= evidence_service.EVIDENCE_ORPHAN_SWEEP_MAX_BATCHES
        assert timeouts
        assert all(value >= 1 for value in timeouts)
        assert all(value <= budget_ms for value in timeouts)
        assert timeouts == sorted(timeouts, reverse=True)
        assert any(value < budget_ms for value in timeouts)
        assert len(timeouts) >= 4
        with factory() as session:
            survivors = set(session.scalars(select(StudyEvidence.id)))
        assert len(survivors) == len(orphan_ids) - deleted
        assert survivors < set(orphan_ids)


def test_orphan_sweep_simulated_57014_mid_batch_zero_committed_deletions_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeOrig(Exception):
        def __init__(self, *, sqlstate: str) -> None:
            super().__init__("statement timeout")
            self.sqlstate = sqlstate

    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "head")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-sweep-57014")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        old = datetime.now(UTC) - timedelta(hours=2)
        with factory() as session:
            orphan_ids: list[str] = []
            for index in range(3):
                row = _seed_evidence_pg(
                    session,
                    profile_id=profile_id,
                    label=f"PG 57014 orphan {index}",
                    created_at=old,
                )
                orphan_ids.append(row.id)
            session.commit()
        original_recheck = evidence_service._recheck_orphan_evidence_ids
        calls = {"count": 0}

        def failing_recheck(
            session: Any, candidate_ids: Any, target_profile: str | None
        ) -> list[str]:
            calls["count"] += 1
            if calls["count"] == 2:
                raise OperationalError("SELECT 1", {}, _FakeOrig(sqlstate="57014"))
            return original_recheck(session, candidate_ids, target_profile)

        monkeypatch.setattr(evidence_service, "_recheck_orphan_evidence_ids", failing_recheck)
        with factory() as session, pytest.raises(TrashLockTimeout):
            purge_orphan_evidence(
                session,
                profile_id=profile_id,
                batch_size=1,
                grace_seconds=0,
            )
        assert calls["count"] == 2
        with factory() as session:
            assert set(session.scalars(select(StudyEvidence.id))) == set(orphan_ids)


def test_source_migration_postgres() -> None:
    """0051 source revisions/units, evidence FK, anchor columns and kinds round-trip."""
    from app.domain.models import DocumentAnchor, SourceRevision, SourceUnit

    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "0050_operation_ledger_expires_at")
        _user_id, profile_id = _seed_profile_pg(engine, prefix="pg-source")
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            course = Course(profile_id=profile_id, title="PG source")
            session.add(course)
            session.flush()
            material = Material(
                profile_id=profile_id,
                course_id=course.id,
                kind="md",
                title="Existing",
                filename="existing.md",
                status="ready",
            )
            session.add(material)
            session.commit()
            material_id = material.id
            course_id = course.id
        anchor_id = str(uuid.uuid4())
        evidence_id = str(uuid.uuid4())
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO document_anchors "
                    "(id, profile_id, material_id, anchor_kind, payload, color, source, "
                    " created_at, updated_at) "
                    "VALUES (:id, :profile_id, :material_id, 'card_ref', "
                    " CAST(:payload AS json), 'yellow', 'user', now(), now())"
                ),
                {
                    "id": uuid.UUID(anchor_id),
                    "profile_id": uuid.UUID(profile_id),
                    "material_id": uuid.UUID(material_id),
                    "payload": '{"exercise_id": "pg-exercise"}',
                },
            )
            conn.execute(
                text(
                    "INSERT INTO study_evidence "
                    "(id, profile_id, material_id, anchor_id, revision_id, evidence_kind, "
                    " safe_label, retention, quote, locator_schema_version, locator, "
                    " created_via, created_at) "
                    "VALUES (:id, :profile_id, :material_id, :anchor_id, :revision_id, "
                    " 'material', 'Existing evidence', 'excerpt', 'keep', 1, "
                    " CAST(:locator AS jsonb), 'study_ui', now())"
                ),
                {
                    "id": uuid.UUID(evidence_id),
                    "profile_id": uuid.UUID(profile_id),
                    "material_id": uuid.UUID(material_id),
                    "anchor_id": uuid.UUID(anchor_id),
                    "revision_id": uuid.uuid4(),
                    "locator": '{"coordinate_space": "chunk", "chunk_id": "c1"}',
                },
            )
        assert (
            _scalar(engine, "SELECT count(*) FROM study_evidence WHERE revision_id IS NOT NULL")
            == 1
        )

        command.upgrade(alembic_cfg, "head")
        assert _relation_exists(engine, "source_revisions")
        assert _relation_exists(engine, "source_units")
        anchor_columns = _columns(engine, "document_anchors")
        assert anchor_columns["quote_mac"]["is_nullable"] == "YES"
        assert anchor_columns["mac_key_version"]["is_nullable"] == "YES"
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_constraint "
                "WHERE conname = 'fk_study_evidence_revision_id'",
            )
            == 1
        )
        fk_def = _scalar(
            engine,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'fk_study_evidence_revision_id'",
        )
        assert "source_revisions(id)" in str(fk_def)
        assert "ON DELETE SET NULL" in str(fk_def)
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_study_evidence_revision_id'",
            )
            == 1
        )
        assert (
            _scalar(engine, "SELECT count(*) FROM study_evidence WHERE revision_id IS NOT NULL")
            == 0
        )
        assert (
            _rows(
                engine,
                "SELECT id, locator FROM study_evidence",
            )[0]["locator"]["coordinate_space"]
            == "chunk"
        )
        kind_check = _scalar(
            engine,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_materials_kind_allowed'",
        )
        assert "code" in str(kind_check)
        assert "notebook" in str(kind_check)
        anchor_check = _scalar(
            engine,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_document_anchors_anchor_kind_allowed'",
        )
        assert "code_range" in str(anchor_check)
        assert "cell_range" in str(anchor_check)
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_materials_id_profile'",
            )
            == 1
        )
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_source_units_profile_id'",
            )
            == 1
        )

        with factory() as session:
            code_material = Material(
                profile_id=profile_id,
                course_id=course_id,
                kind="code",
                title="Code",
                filename="code.py",
                status="ready",
            )
            notebook_material = Material(
                profile_id=profile_id,
                course_id=course_id,
                kind="notebook",
                title="Notebook",
                filename="notebook.ipynb",
                status="ready",
            )
            session.add_all([code_material, notebook_material])
            session.flush()
            revision = SourceRevision(
                profile_id=profile_id,
                material_id=code_material.id,
                revision_key="pg-rev",
                format_id="code",
                projector_version="1",
                projection_status="ready",
                truncated=False,
            )
            session.add(revision)
            session.flush()
            digest = "b" * 64
            session.add(
                SourceUnit(
                    revision_id=revision.id,
                    unit_key="code",
                    profile_id=profile_id,
                    ordinal=0,
                    kind="code",
                    text="print",
                    byte_length=5,
                    source_digest=digest,
                    line_starts=[0],
                    line_count=1,
                )
            )
            source_payload = {
                "coordinate_space": "source",
                "format_id": "code",
                "revision_id": revision.id,
                "revision_key": "pg-rev",
                "unit_key": "code",
                "source_digest": digest,
                "start_byte": 0,
                "end_byte": 5,
                "start_utf16": 0,
                "end_utf16": 5,
                "line_start": 1,
                "line_end": 2,
                "column_start": 0,
                "column_end": 5,
                "unit_kind": "code",
            }
            code_anchor = DocumentAnchor(
                profile_id=profile_id,
                material_id=code_material.id,
                anchor_kind="code_range",
                payload=source_payload,
                source="user",
            )
            cell_anchor = DocumentAnchor(
                profile_id=profile_id,
                material_id=notebook_material.id,
                anchor_kind="cell_range",
                payload={**source_payload, "format_id": "notebook", "unit_kind": "notebook_code"},
                source="user",
            )
            session.add_all([code_anchor, cell_anchor])
            session.flush()
            session.add(
                StudyEvidence(
                    profile_id=profile_id,
                    material_id=code_material.id,
                    anchor_id=code_anchor.id,
                    revision_id=revision.id,
                    evidence_kind="material",
                    format_id="code",
                    safe_label="code.py:1",
                    quote="print",
                    locator_schema_version=2,
                    locator=source_payload,
                )
            )
            session.commit()
            code_material_id = code_material.id

        command.downgrade(alembic_cfg, "0050_operation_ledger_expires_at")
        assert not _relation_exists(engine, "source_units")
        assert not _relation_exists(engine, "source_revisions")
        assert "quote_mac" not in _columns(engine, "document_anchors")
        assert "mac_key_version" not in _columns(engine, "document_anchors")
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_constraint "
                "WHERE conname = 'fk_study_evidence_revision_id'",
            )
            == 0
        )
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_study_evidence_revision_id'",
            )
            == 1
        )
        downgraded = {
            str(row["id"]): (str(row["kind"]), str(row["status"]))
            for row in _rows(engine, "SELECT id, kind, status FROM materials")
        }
        assert downgraded[code_material_id][0] == "txt"
        assert downgraded[code_material_id][1] == "missing"
        assert "code" not in str(
            _scalar(
                engine,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_materials_kind_allowed'",
            )
        )
        assert (
            _scalar(
                engine,
                "SELECT count(*) FROM document_anchors "
                "WHERE anchor_kind IN ('code_range', 'cell_range')",
            )
            == 0
        )
        assert (
            _scalar(engine, "SELECT count(*) FROM study_evidence WHERE revision_id IS NOT NULL")
            >= 1
        )

        command.upgrade(alembic_cfg, "head")
        assert _relation_exists(engine, "source_revisions")
        assert (
            _scalar(engine, "SELECT count(*) FROM study_evidence WHERE revision_id IS NOT NULL")
            == 0
        )


def test_mcp_bindings_migration_postgres_round_trip() -> None:
    """0052 MCP binding tables, CHECKs, indexes, FKs and round-trip on PostgreSQL."""
    from app.domain.models import (
        McpAudit,
        McpBinding,
        McpEpoch,
        McpGrant,
        McpPairingCode,
        McpPayload,
        McpReceipt,
        McpReplay,
        McpRevocation,
    )

    tables = (
        "mcp_bindings",
        "mcp_grants",
        "mcp_pairing_codes",
        "mcp_epochs",
        "mcp_replay",
        "mcp_receipts",
        "mcp_payloads",
        "mcp_revocations",
        "mcp_audit",
    )
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "0051_source_revisions")
        user_id, profile_id = _seed_profile_pg(engine, prefix="pg-mcp")
        assert all(not _relation_exists(engine, table) for table in tables)

        command.upgrade(alembic_cfg, "head")
        for table in tables:
            assert _relation_exists(engine, table), table
        bindings = _columns(engine, "mcp_bindings")
        assert bindings["id"]["data_type"] == "uuid"
        assert bindings["scopes"]["data_type"] == "jsonb"
        assert bindings["allowed_node_ids"]["is_nullable"] == "YES"
        assert bindings["legacy_local_only"]["is_nullable"] == "NO"
        assert _columns(engine, "mcp_audit")["details"]["data_type"] == "jsonb"
        for constraint, expected in (
            ("ck_mcp_bindings_client_kind_allowed", "harness"),
            ("ck_mcp_grants_scope_allowed", "study.read"),
            ("ck_mcp_grants_scope_allowed", "study.propose"),
            ("ck_mcp_audit_created_via_allowed", "exchange"),
            ("ck_mcp_audit_outcome_allowed", "denied"),
            ("ck_mcp_revocations_kind_allowed", "payload"),
        ):
            body = _scalar(
                engine,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name",
                {"name": constraint},
            )
            assert expected in str(body), (constraint, body)
        for index in (
            "uq_mcp_bindings_token_hash",
            "uq_mcp_grants_binding_scope",
            "uq_mcp_pairing_codes_code_hash",
            "uq_mcp_replay_binding_jti",
        ):
            assert (
                _scalar(
                    engine,
                    "SELECT count(*) FROM pg_indexes WHERE indexname = :name",
                    {"name": index},
                )
                == 1
            ), index
        for constraint, expected in (
            ("fk_mcp_bindings_user_id", "ON DELETE CASCADE"),
            ("fk_mcp_grants_binding_id", "mcp_bindings(id)"),
            ("fk_mcp_audit_binding_id", "ON DELETE SET NULL"),
            ("fk_mcp_receipts_binding_id", "mcp_bindings(id)"),
        ):
            body = _scalar(
                engine,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name",
                {"name": constraint},
            )
            assert expected in str(body), (constraint, body)

        factory = sessionmaker(bind=engine, expire_on_commit=False)
        now = datetime.now(UTC)
        with factory() as session:
            binding = McpBinding(
                user_id=user_id,
                profile_id=profile_id,
                client_id="pg-harness",
                client_kind="harness",
                token_hash="c" * 64,
                scopes=["study.read"],
                expires_at=now + timedelta(days=1),
                epoch=1,
                legacy_local_only=False,
            )
            session.add(binding)
            session.flush()
            session.add_all(
                [
                    McpGrant(
                        binding_id=binding.id,
                        profile_id=profile_id,
                        scope="study.read",
                    ),
                    McpPairingCode(
                        code_hash="d" * 64,
                        user_id=user_id,
                        profile_id=profile_id,
                        client_id="pg-pending",
                        client_kind="harness",
                        scopes=["study.read"],
                        expires_at=now + timedelta(minutes=5),
                    ),
                    McpEpoch(
                        key="current",
                        epoch=1,
                        restore_marker="pg-marker",
                    ),
                    McpReplay(
                        binding_id=binding.id,
                        jti="pg-jti",
                        epoch=1,
                        expires_at=now + timedelta(minutes=5),
                    ),
                    McpReceipt(
                        binding_id=binding.id,
                        receipt_hash="e" * 64,
                        expires_at=now + timedelta(minutes=5),
                    ),
                    McpPayload(
                        binding_id=binding.id,
                        payload_hash="f" * 64,
                        expires_at=now + timedelta(minutes=5),
                    ),
                    McpRevocation(
                        kind="binding",
                        identifier=binding.id,
                        epoch=1,
                        reason="pg-test",
                    ),
                    McpAudit(
                        binding_id=binding.id,
                        user_id=user_id,
                        profile_id=profile_id,
                        created_via="stdio",
                        tool="list_courses",
                        outcome="ok",
                        details={"count": 1},
                    ),
                ]
            )
            session.commit()
            binding_id = str(binding.id)
        assert _scalar(engine, "SELECT count(*) FROM mcp_bindings") == 1
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text("UPDATE mcp_grants SET scope = 'study.write' WHERE binding_id = :id"),
                {"id": uuid.UUID(binding_id)},
            )
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text("UPDATE mcp_bindings SET client_kind = 'unknown' WHERE id = :id"),
                {"id": uuid.UUID(binding_id)},
            )

        command.downgrade(alembic_cfg, "0051_source_revisions")
        for table in tables:
            assert not _relation_exists(engine, table), table
        assert _relation_exists(engine, "source_revisions")
        assert _relation_exists(engine, "mcp_bindings") is False
        assert _scalar(engine, "SELECT count(*) FROM profiles") == 1

        command.upgrade(alembic_cfg, "head")
        for table in tables:
            assert _relation_exists(engine, table), table
        assert _scalar(engine, "SELECT count(*) FROM mcp_bindings") == 0


def test_study_proposals_migration_postgres_round_trip() -> None:
    """0053 proposal/evidence-link tables, CHECKs, indexes, FKs and round-trip."""
    from app.domain.models import McpBinding, StudyProposal, StudyProposalEvidence

    tables = ("study_proposals", "study_proposal_evidence")
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "0052_mcp_bindings")
        user_id, profile_id = _seed_profile_pg(engine, prefix="pg-0053")
        assert all(not _relation_exists(engine, table) for table in tables)

        command.upgrade(alembic_cfg, "head")
        for table in tables:
            assert _relation_exists(engine, table), table
        proposal_columns = _columns(engine, "study_proposals")
        assert proposal_columns["id"]["data_type"] == "uuid"
        assert proposal_columns["payload"]["data_type"] == "jsonb"
        assert proposal_columns["node_id"]["is_nullable"] == "YES"
        assert proposal_columns["binding_id"]["is_nullable"] == "YES"
        link_columns = _columns(engine, "study_proposal_evidence")
        assert link_columns["proposal_id"]["data_type"] == "uuid"
        assert link_columns["evidence_id"]["data_type"] == "uuid"
        assert link_columns["retention"]["is_nullable"] == "NO"
        for constraint, expected in (
            ("ck_study_proposals_kind_allowed", "note"),
            ("ck_study_proposals_status_allowed", "pending"),
            ("ck_study_proposals_status_allowed", "stale"),
            ("ck_study_proposals_created_via_allowed", "external_harness"),
            ("ck_study_proposals_client_kind_allowed", "harness"),
            ("ck_study_proposals_stale_reason_allowed", "duplicate_card"),
            ("ck_study_proposal_evidence_retention_allowed", "reference_only"),
        ):
            body = _scalar(
                engine,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name",
                {"name": constraint},
            )
            assert expected in str(body), (constraint, body)
        for index in (
            "uq_study_proposals_binding_operation",
            "uq_study_proposal_evidence_proposal_ordinal",
            "uq_study_proposal_evidence_proposal_evidence",
            "uq_study_proposal_evidence_proposal_handle",
        ):
            assert (
                _scalar(
                    engine,
                    "SELECT count(*) FROM pg_indexes WHERE indexname = :name",
                    {"name": index},
                )
                == 1
            ), index
        for constraint, expected in (
            ("fk_study_proposals_profile_id", "ON DELETE CASCADE"),
            ("fk_study_proposals_binding_id", "ON DELETE SET NULL"),
            ("fk_study_proposals_course_id", "ON DELETE CASCADE"),
            (
                "fk_study_proposal_evidence_evidence_profile",
                "study_evidence(id, profile_id)",
            ),
        ):
            body = _scalar(
                engine,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name",
                {"name": constraint},
            )
            assert expected in str(body), (constraint, body)

        factory = sessionmaker(bind=engine, expire_on_commit=False)
        now = datetime.now(UTC)
        with factory() as session:
            binding = McpBinding(
                user_id=user_id,
                profile_id=profile_id,
                client_id="pg-harness",
                client_kind="harness",
                token_hash="9" * 64,
                scopes=["study.propose"],
                expires_at=now + timedelta(days=1),
                epoch=1,
                legacy_local_only=False,
            )
            session.add(binding)
            session.flush()
            course_id = uuid.uuid4()
            session.execute(
                text(
                    "INSERT INTO courses "
                    "(id, profile_id, title, origin, hidden, created_at, updated_at) "
                    "VALUES (:id, :profile_id, :title, 'manual', false, now(), now())"
                ),
                {"id": course_id, "profile_id": profile_id, "title": "PG proposal course"},
            )
            evidence = _seed_evidence_pg(session, profile_id=profile_id, label="pg proposal")
            proposal = StudyProposal(
                profile_id=profile_id,
                binding_id=binding.id,
                client_id="pg-harness",
                client_kind="harness",
                created_via="external_harness",
                kind="note",
                status="pending",
                client_operation_id="pg-op-1",
                request_digest="a" * 64,
                payload={
                    "course_id": str(course_id),
                    "node_id": None,
                    "title": "PG note",
                    "body_md": "PG body",
                    "tags": [],
                },
                course_id=course_id,
                node_id=None,
                evidence_count=1,
                evidence_digest="b" * 64,
                expires_at=now + timedelta(days=7),
            )
            session.add(proposal)
            session.flush()
            session.add(
                StudyProposalEvidence(
                    profile_id=profile_id,
                    proposal_id=proposal.id,
                    evidence_id=evidence.id,
                    ordinal=0,
                    handle="e0",
                    retention="excerpt",
                )
            )
            session.commit()
            assert _scalar(engine, "SELECT count(*) FROM study_proposals") == 1
            assert _scalar(engine, "SELECT count(*) FROM study_proposal_evidence") == 1
            first_proposal_id = str(proposal.id)

        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text("UPDATE study_proposals SET status = 'bogus' WHERE id = :id"),
                {"id": uuid.UUID(first_proposal_id)},
            )
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text("UPDATE study_proposals SET stale_reason = 'bogus' WHERE id = :id"),
                {"id": uuid.UUID(first_proposal_id)},
            )

        command.downgrade(alembic_cfg, "0052_mcp_bindings")
        for table in tables:
            assert not _relation_exists(engine, table), table
        assert _relation_exists(engine, "mcp_bindings")
        command.upgrade(alembic_cfg, "head")
        for table in tables:
            assert _relation_exists(engine, table), table
        assert _scalar(engine, "SELECT count(*) FROM study_proposals") == 0


def test_ai_user_scope_migration_postgres_round_trip() -> None:
    """0054 account scope, backfill, course cleanup, constraints and downgrade."""
    tables = ("user_task_assignments", "user_default_task_assignments")
    with _MIGRATION_LOCK, _scratch_database() as (alembic_cfg, engine):
        command.upgrade(alembic_cfg, "0053_study_proposals")
        user_id, profile_id = _seed_profile_pg(engine, prefix="pg-0054")
        provider_id = uuid.uuid4()
        model_id = uuid.uuid4()
        course_id = uuid.uuid4()
        now = datetime.now(UTC)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO courses (id, profile_id, title, origin, hidden, "
                    "created_at, updated_at) VALUES (:id, :profile_id, 'PG scope course', "
                    "'manual', false, :now, :now)"
                ),
                {
                    "id": course_id,
                    "profile_id": uuid.UUID(profile_id),
                    "now": now,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO providers (id, name, type, base_url, keyring_ref, "
                    "enabled, created_at) VALUES (:id, 'PG legacy', "
                    "'openai_compatible', 'http://localhost/v1', 'provider:legacy', "
                    "true, :now)"
                ),
                {"id": provider_id, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO models (id, provider_id, external_id, label, caps, "
                    "enabled, missing, discovered_at, last_seen_at) "
                    "VALUES (:id, :provider_id, 'pg-m', 'pg-m', '[\"text\"]'::jsonb, "
                    "true, false, :now, :now)"
                ),
                {"id": model_id, "provider_id": provider_id, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO course_task_assignments (course_id, task, model_id) "
                    "VALUES (:course_id, 'embeddings', :model_id), "
                    "(:course_id, 'chat', :model_id)"
                ),
                {"course_id": course_id, "model_id": model_id},
            )
            conn.execute(
                text(
                    "INSERT INTO course_default_task_assignments "
                    "(course_id, requires, model_id) VALUES "
                    "(:course_id, 'embeddings', :model_id), "
                    "(:course_id, 'text', :model_id)"
                ),
                {"course_id": course_id, "model_id": model_id},
            )
        assert all(not _relation_exists(engine, table) for table in tables)

        command.upgrade(alembic_cfg, "head")
        for table in tables:
            assert _relation_exists(engine, table), table
        provider_columns = _columns(engine, "providers")
        assert provider_columns["scope"]["data_type"] == "character varying"
        assert provider_columns["scope"]["is_nullable"] == "NO"
        assert provider_columns["user_id"]["data_type"] == "uuid"
        assert provider_columns["user_id"]["is_nullable"] == "YES"
        assert (
            _scalar(
                engine,
                "SELECT keyring_ref FROM providers WHERE id = :id",
                {"id": provider_id},
            )
            == f"provider:{provider_id}"
        )
        assert (
            _scalar(
                engine,
                "SELECT task FROM course_task_assignments WHERE course_id = :id",
                {"id": course_id},
            )
            == "chat"
        )
        assert (
            _scalar(
                engine,
                "SELECT requires FROM course_default_task_assignments WHERE course_id = :id",
                {"id": course_id},
            )
            == "text"
        )
        fk = _scalar(
            engine,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'fk_models_provider_id'",
        )
        assert "providers(id)" in str(fk)
        for index in (
            "uq_providers_system_name",
            "uq_providers_user_name",
            "ix_providers_scope_user_id",
        ):
            assert (
                _scalar(
                    engine,
                    "SELECT count(*) FROM pg_indexes WHERE indexname = :name",
                    {"name": index},
                )
                == 1
            ), index
        for constraint, expected in (
            ("ck_providers_scope_allowed", "user"),
            ("ck_providers_scope_user_consistent", "scope"),
            ("ck_course_task_assignments_task_not_embeddings", "embeddings"),
            ("ck_course_default_task_assignments_requires_not_embeddings", "embeddings"),
            ("ck_user_task_assignments_task_not_embeddings", "embeddings"),
            ("ck_user_default_task_assignments_requires_not_embeddings", "embeddings"),
        ):
            body = _scalar(
                engine,
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name",
                {"name": constraint},
            )
            assert expected in str(body), (constraint, body)
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO user_task_assignments (user_id, task) "
                    "VALUES (:user_id, 'embeddings')"
                ),
                {"user_id": uuid.UUID(user_id)},
            )

        command.downgrade(alembic_cfg, "0053_study_proposals")
        for table in tables:
            assert not _relation_exists(engine, table), table
        provider_columns = _columns(engine, "providers")
        assert "scope" not in provider_columns and "user_id" not in provider_columns
        assert _scalar(engine, "SELECT count(*) FROM providers") == 1
        fk = _scalar(
            engine,
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'fk_models_provider_id'",
        )
        assert "providers(id)" in str(fk)
        command.upgrade(alembic_cfg, "head")
        assert (
            _scalar(
                engine,
                "SELECT keyring_ref FROM providers WHERE id = :id",
                {"id": provider_id},
            )
            == f"provider:{provider_id}"
        )
