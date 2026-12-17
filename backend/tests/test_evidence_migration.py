from __future__ import annotations

import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from migration_head import HEAD_REVISION

from alembic import command


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _connect(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        return {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def _columns(db_path: Path, table: str) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def _uid() -> str:
    return uuid.uuid4().hex


def _seed_user_profile(connection: sqlite3.Connection) -> str:
    user_id, profile_id = _uid(), _uid()
    now = datetime.now(UTC).isoformat()
    connection.execute(
        "INSERT INTO users "
        "(id, email, password_hash, full_name, is_active, is_admin, "
        " failed_login_attempts, locked_until, token_version, oidc_issuer, "
        " oidc_subject, created_at, updated_at) "
        "VALUES (?, ?, NULL, '', 1, 0, 0, NULL, 1, NULL, NULL, ?, ?)",
        (user_id, f"{user_id}@test.local", now, now),
    )
    connection.execute(
        "INSERT INTO profiles "
        "(id, user_id, name, is_default, color, preferences, created_at, "
        " updated_at, last_used_at) "
        "VALUES (?, ?, 'Default', 1, NULL, NULL, ?, ?, NULL)",
        (profile_id, user_id, now, now),
    )
    return profile_id


def test_evidence_migration_up_down_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "evidence.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")

    assert {
        "study_evidence",
        "chat_message_evidence",
        "note_evidence",
        "card_evidence",
        "operation_ledger",
    } <= _tables(db_path)
    assert {
        "profile_id",
        "material_id",
        "note_id",
        "anchor_id",
        "revision_id",
        "evidence_kind",
        "safe_label",
        "retention",
        "quote",
        "quote_mac",
        "mac_key_version",
        "locator_schema_version",
        "locator",
        "verification_state",
        "created_via",
        "created_at",
    } <= _columns(db_path, "study_evidence")
    assert "profile_id" in _columns(db_path, "chat_messages")
    assert "handle" in _columns(db_path, "chat_message_evidence")
    assert "handle" in _columns(db_path, "note_evidence")
    assert "handle" in _columns(db_path, "card_evidence")
    assert "request_mac_version" in _columns(db_path, "operation_ledger")
    assert "expires_at" in _columns(db_path, "operation_ledger")

    with _connect(db_path) as connection:
        profile_id = _seed_user_profile(connection)
        now = datetime.now(UTC).isoformat()
        base = (
            "INSERT INTO study_evidence "
            "(id, profile_id, evidence_kind, safe_label, retention, quote, locator, "
            " locator_schema_version, created_via, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, 'study_ui', ?)"
        )
        connection.execute(
            base,
            (_uid(), profile_id, "paste", "Excerpt", "excerpt", "kept", None, now),
        )
        connection.execute(
            base,
            (_uid(), profile_id, "paste", "Reference", "reference_only", None, None, now),
        )
        connection.execute(
            base,
            (_uid(), profile_id, "paste", "Redacted", "redacted", None, None, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                base,
                (_uid(), profile_id, "paste", "Bad", "reference_only", "kept", None, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                base,
                (_uid(), profile_id, "paste", "Bad", "redacted", None, "{}", now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                base,
                (_uid(), profile_id, "paste", "Bad", "redacted", "kept", None, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO study_evidence "
                "(id, profile_id, evidence_kind, safe_label, revision_id, created_at) "
                "VALUES (?, ?, 'paste', 'Bad', ?, ?)",
                (_uid(), profile_id, _uid(), now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO study_evidence "
                "(id, profile_id, evidence_kind, safe_label, created_at) "
                "VALUES (?, ?, 'paste', '', ?)",
                (_uid(), profile_id, now),
            )
        connection.execute(
            "INSERT INTO operation_ledger "
            "(id, profile_id, action, client_operation_id, request_digest, status, "
            " result_kind, result_id, created_at, expires_at) "
            "VALUES (?, ?, 'evidence.create', 'op-1', ?, 'completed', 'evidence', ?, ?, ?)",
            (_uid(), profile_id, "0" * 64, _uid(), now, now),
        )
        version_row = connection.execute(
            "SELECT request_mac_version FROM operation_ledger WHERE client_operation_id = 'op-1'"
        ).fetchone()
        assert version_row is not None
        assert version_row[0] == "v1"
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO operation_ledger "
                "(id, profile_id, action, client_operation_id, request_digest, status, "
                " result_kind, result_id, created_at, expires_at) "
                "VALUES (?, ?, 'evidence.create', 'op-1', ?, 'completed', 'evidence', ?, ?, ?)",
                (_uid(), profile_id, "0" * 64, _uid(), now, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO operation_ledger "
                "(id, profile_id, action, client_operation_id, request_digest, status, "
                " result_kind, result_id, created_at) "
                "VALUES (?, ?, 'evidence.create', 'op-no-expiry', ?, 'completed', "
                " 'evidence', ?, ?)",
                (_uid(), profile_id, "0" * 64, _uid(), now),
            )

    command.downgrade(cfg, "0045_persona_drafts_and_limits")
    assert "study_evidence" not in _tables(db_path)
    assert "chat_message_evidence" not in _tables(db_path)
    assert "note_evidence" not in _tables(db_path)
    assert "card_evidence" not in _tables(db_path)
    assert "operation_ledger" not in _tables(db_path)

    command.upgrade(cfg, "head")
    assert "study_evidence" in _tables(db_path)
    with sqlite3.connect(db_path) as raw:
        version = raw.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert version == HEAD_REVISION
        assert raw.execute("SELECT COUNT(*) FROM study_evidence").fetchone()[0] == 0


def test_turn_metadata_and_ledger_migration_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "turn_metadata.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    assert {
        "turn_mode",
        "intent",
        "approved_provider_digest",
    } <= _columns(db_path, "chat_messages")
    assert "result_job_id" in _columns(db_path, "operation_ledger")

    with _connect(db_path) as connection:
        profile_id = _seed_user_profile(connection)
        now = datetime.now(UTC).isoformat()
        session_id = _uid()
        connection.execute(
            "INSERT INTO chat_sessions (id, profile_id, title, public_id, created_at) "
            "VALUES (?, ?, 't', ?, ?)",
            (session_id, profile_id, _uid(), now),
        )
        base = (
            "INSERT INTO chat_messages "
            "(id, session_id, profile_id, role, blocks, turn_mode, intent, "
            " approved_provider_digest, created_at) "
            "VALUES (?, ?, ?, 'user', '[]', ?, ?, ?, ?)"
        )
        connection.execute(
            base,
            (_uid(), session_id, profile_id, "fresh", "theory", "a" * 64, now),
        )
        connection.execute(
            base,
            (_uid(), session_id, profile_id, None, None, None, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                base,
                (_uid(), session_id, profile_id, "bogus", "ask", None, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                base,
                (_uid(), session_id, profile_id, "continue", "bogus", None, now),
            )
        connection.execute(
            "INSERT INTO operation_ledger "
            "(id, profile_id, action, client_operation_id, request_digest, status, "
            " result_kind, result_id, result_job_id, created_at, expires_at) "
            "VALUES (?, ?, 'chat.turn.create', 'op-2', ?, 'completed', "
            " 'chat_message', ?, ?, ?, ?)",
            (_uid(), profile_id, "0" * 64, _uid(), _uid(), now, now),
        )

    command.downgrade(cfg, "0047_study_evidence")
    assert "turn_mode" not in _columns(db_path, "chat_messages")
    assert "intent" not in _columns(db_path, "chat_messages")
    assert "approved_provider_digest" not in _columns(db_path, "chat_messages")
    assert "result_job_id" not in _columns(db_path, "operation_ledger")
    assert "study_evidence" in _tables(db_path)
    command.upgrade(cfg, "head")
    assert "turn_mode" in _columns(db_path, "chat_messages")
    assert "result_job_id" in _columns(db_path, "operation_ledger")


def test_evidence_migration_backfills_chat_message_profile(tmp_path: Path) -> None:
    db_path = tmp_path / "backfill.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0045_persona_drafts_and_limits")
    with _connect(db_path) as connection:
        profile_id = _seed_user_profile(connection)
        now = datetime.now(UTC).isoformat()
        session_id = _uid()
        message_id = _uid()
        connection.execute(
            "INSERT INTO chat_sessions (id, profile_id, title, public_id, created_at) "
            "VALUES (?, ?, 't', ?, ?)",
            (session_id, profile_id, _uid(), now),
        )
        connection.execute(
            "INSERT INTO chat_messages (id, session_id, role, blocks, created_at) "
            "VALUES (?, ?, 'user', '[]', ?)",
            (message_id, session_id, now),
        )
    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        row = raw.execute(
            "SELECT profile_id FROM chat_messages WHERE id = ?", (message_id,)
        ).fetchone()
        assert row is not None
        assert row[0] == profile_id


def test_evidence_json_null_locator_backfill_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "locator_backfill.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0048_turn_metadata_and_ledger")
    null_id, object_id = _uid(), _uid()
    with _connect(db_path) as connection:
        profile_id = _seed_user_profile(connection)
        now = datetime.now(UTC).isoformat()
        sql = (
            "INSERT INTO study_evidence "
            "(id, profile_id, evidence_kind, safe_label, retention, quote, locator, "
            " locator_schema_version, created_via, created_at) "
            "VALUES (?, ?, 'paste', 'Evidence', 'excerpt', 'kept', ?, 1, 'study_ui', ?)"
        )
        connection.execute(sql, (null_id, profile_id, "null", now))
        connection.execute(
            sql,
            (object_id, profile_id, '{"coordinate_space":"chunk","chunk_id":"c1"}', now),
        )
        connection.commit()
        assert (
            connection.execute(
                "SELECT json_type(locator) FROM study_evidence WHERE id = ?", (null_id,)
            ).fetchone()[0]
            == "null"
        )
    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT version_num FROM alembic_version").fetchone()[0] == HEAD_REVISION
        assert (
            raw.execute(
                "SELECT locator IS NULL FROM study_evidence WHERE id = ?", (null_id,)
            ).fetchone()[0]
            == 1
        )
        kept = raw.execute(
            "SELECT locator IS NULL, json_type(locator), locator FROM study_evidence WHERE id = ?",
            (object_id,),
        ).fetchone()
        assert kept[0] == 0
        assert kept[1] == "object"
        assert "coordinate_space" in kept[2]
    command.downgrade(cfg, "0048_turn_metadata_and_ledger")
    assert (
        _connect(db_path)
        .execute("SELECT locator IS NULL FROM study_evidence WHERE id = ?", (null_id,))
        .fetchone()[0]
        == 1
    )
    command.upgrade(cfg, "head")


def test_evidence_migration_rejects_cross_profile_links_and_duplicate_handle(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "constraints.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    with _connect(db_path) as connection:
        profile_a = _seed_user_profile(connection)
        profile_b = _seed_user_profile(connection)
        now = datetime.now(UTC).isoformat()
        evidence_a = _uid()
        evidence_a2 = _uid()
        evidence_b = _uid()
        evidence_sql = (
            "INSERT INTO study_evidence "
            "(id, profile_id, evidence_kind, safe_label, retention, quote, "
            " locator_schema_version, created_via, created_at) "
            "VALUES (?, ?, 'paste', 'Excerpt', 'excerpt', 'kept', 1, 'study_ui', ?)"
        )
        for evidence_id, profile_id in (
            (evidence_a, profile_a),
            (evidence_a2, profile_a),
            (evidence_b, profile_b),
        ):
            connection.execute(evidence_sql, (evidence_id, profile_id, now))
        session_a, session_b = _uid(), _uid()
        for session_id, profile_id in ((session_a, profile_a), (session_b, profile_b)):
            connection.execute(
                "INSERT INTO chat_sessions (id, profile_id, title, public_id, created_at) "
                "VALUES (?, ?, 't', ?, ?)",
                (session_id, profile_id, _uid(), now),
            )
        message_a, message_b = _uid(), _uid()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO chat_messages "
                "(id, session_id, profile_id, role, blocks, created_at) "
                "VALUES (?, ?, ?, 'user', '[]', ?)",
                (_uid(), session_a, profile_b, now),
            )
        for message_id, session_id, profile_id in (
            (message_a, session_a, profile_a),
            (message_b, session_b, profile_b),
        ):
            connection.execute(
                "INSERT INTO chat_messages (id, session_id, profile_id, role, blocks, created_at) "
                "VALUES (?, ?, ?, 'user', '[]', ?)",
                (message_id, session_id, profile_id, now),
            )
        assert connection.execute("SELECT COUNT(*) FROM chat_messages").fetchone()[0] == 2
        link_sql = (
            "INSERT INTO chat_message_evidence "
            "(id, profile_id, message_id, evidence_id, ordinal, handle) "
            "VALUES (?, ?, ?, ?, ?, ?)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(link_sql, (_uid(), profile_a, message_a, evidence_b, 0, "e0"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(link_sql, (_uid(), profile_a, message_b, evidence_a, 0, "e0"))
        connection.execute(link_sql, (_uid(), profile_a, message_a, evidence_a, 0, "e0"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(link_sql, (_uid(), profile_a, message_a, evidence_a2, 1, "e0"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(link_sql, (_uid(), profile_a, message_a, evidence_a2, 1, ""))


def test_migration_0050_backfills_prev_head_rows_and_not_null_round_trip_sqlite(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "ledger_expiry.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0049_normalize_evidence_locator")
    assert "expires_at" not in _columns(db_path, "operation_ledger")
    old_created = datetime.now(UTC) - timedelta(days=10)
    recent_created = datetime.now(UTC) - timedelta(days=1)
    with _connect(db_path) as connection:
        profile_id = _seed_user_profile(connection)
        insert_sql = (
            "INSERT INTO operation_ledger "
            "(id, profile_id, action, client_operation_id, request_digest, status, "
            " result_kind, result_id, created_at) "
            "VALUES (?, ?, 'evidence.create', ?, ?, 'completed', 'evidence', ?, ?)"
        )
        connection.execute(
            insert_sql,
            (
                _uid(),
                profile_id,
                "legacy-old-op",
                "0" * 64,
                _uid(),
                old_created.isoformat(),
            ),
        )
        connection.execute(
            insert_sql,
            (
                _uid(),
                profile_id,
                "legacy-recent-op",
                "0" * 64,
                _uid(),
                recent_created.isoformat(),
            ),
        )
        connection.executemany(
            insert_sql,
            [
                (
                    _uid(),
                    profile_id,
                    f"legacy-filler-{index:03d}",
                    "0" * 64,
                    _uid(),
                    (recent_created + timedelta(seconds=index)).isoformat(),
                )
                for index in range(500)
            ],
        )
        connection.commit()
    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT version_num FROM alembic_version").fetchone()[0] == HEAD_REVISION
        assert "expires_at" in _columns(db_path, "operation_ledger")
        rows = {
            row[0]: tuple(
                value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
                for value in (
                    datetime.fromisoformat(row[1]),
                    datetime.fromisoformat(row[2]),
                )
            )
            for row in raw.execute(
                "SELECT client_operation_id, created_at, expires_at FROM operation_ledger"
            )
        }
        assert len(rows) == 502
        for created, expires in rows.values():
            assert expires - created == timedelta(days=7)
        assert rows["legacy-old-op"][1] - rows["legacy-old-op"][0] == timedelta(days=7)
        assert rows["legacy-recent-op"][1] - rows["legacy-recent-op"][0] == timedelta(days=7)
        assert rows["legacy-old-op"][1] < datetime.now(UTC)
        assert rows["legacy-recent-op"][1] > datetime.now(UTC)
        indexes = {row[1] for row in raw.execute("PRAGMA index_list(operation_ledger)").fetchall()}
        assert "ix_operation_ledger_expires_at" in indexes
    with _connect(db_path) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO operation_ledger "
            "(id, profile_id, action, client_operation_id, request_digest, status, "
            " result_kind, result_id, created_at) "
            "VALUES (?, ?, 'evidence.create', 'missing-expiry', ?, 'completed', "
            " 'evidence', ?, ?)",
            (_uid(), profile_id, "0" * 64, _uid(), recent_created.isoformat()),
        )
    command.downgrade(cfg, "0049_normalize_evidence_locator")
    assert "expires_at" not in _columns(db_path, "operation_ledger")
    with sqlite3.connect(db_path) as raw:
        downgraded_indexes = {
            row[1] for row in raw.execute("PRAGMA index_list(operation_ledger)").fetchall()
        }
    assert "ix_operation_ledger_expires_at" not in downgraded_indexes
    command.upgrade(cfg, "head")
    assert "expires_at" in _columns(db_path, "operation_ledger")
    with sqlite3.connect(db_path) as raw:
        upgraded_indexes = {
            row[1] for row in raw.execute("PRAGMA index_list(operation_ledger)").fetchall()
        }
    assert "ix_operation_ledger_expires_at" in upgraded_indexes
