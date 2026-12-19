"""0054 account-scoped AI migration shape, backfill and downgrade."""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _insert_minimum(connection: sqlite3.Connection, table: str, values: dict[str, object]) -> None:
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    row: dict[str, object] = dict(values)
    for _cid, name, col_type, notnull, default, _pk in columns:
        if name in row or not notnull or default is not None:
            continue
        upper = str(col_type).upper()
        if "INT" in upper or "BOOL" in upper or "FLOAT" in upper:
            row[name] = 0
        elif "DATE" in upper or "TIME" in upper:
            row[name] = "2026-01-01 00:00:00"
        else:
            row[name] = ""
    names = list(row)
    placeholders = ", ".join("?" for _ in names)
    sql = f"INSERT INTO {table} ({', '.join(names)}) VALUES ({placeholders})"
    connection.execute(sql, [row[name] for name in names])


def _table_sql(connection: sqlite3.Connection, table: str) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    assert row is not None
    return str(row[0])


def _model_fk(connection: sqlite3.Connection) -> list[tuple[object, ...]]:
    return list(connection.execute("PRAGMA foreign_key_list(models)"))


def test_migration_backfill_cleanup_constraints_and_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "scope.sqlite3"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0053_study_proposals")
    now = "2026-12-19 10:00:00+00:00"
    user_id = uuid.uuid4().hex
    profile_id = uuid.uuid4().hex
    course_id = uuid.uuid4().hex
    provider_id = uuid.uuid4().hex
    model_id = uuid.uuid4().hex

    raw = sqlite3.connect(db_path)
    _insert_minimum(
        raw,
        "users",
        {
            "id": user_id,
            "email": "legacy@study.local",
            "password_hash": "x",
            "full_name": "",
            "is_active": 1,
            "is_admin": 0,
            "failed_login_attempts": 0,
            "token_version": 1,
            "created_at": now,
            "updated_at": now,
        },
    )
    _insert_minimum(
        raw,
        "profiles",
        {
            "id": profile_id,
            "user_id": user_id,
            "name": "Default",
            "is_default": 1,
            "created_at": now,
            "updated_at": now,
        },
    )
    _insert_minimum(
        raw,
        "courses",
        {
            "id": course_id,
            "profile_id": profile_id,
            "title": "Legacy course",
            "origin": "manual",
            "hidden": 0,
            "created_at": now,
            "updated_at": now,
        },
    )
    raw.execute(
        "INSERT INTO providers (id, name, type, base_url, keyring_ref, enabled, created_at) "
        "VALUES (?, 'Legacy provider', 'openai_compatible', 'http://localhost/v1', "
        "'provider:legacy', 1, ?)",
        (provider_id, now),
    )
    raw.execute(
        "INSERT INTO models (id, provider_id, external_id, label, caps, enabled, missing, "
        "discovered_at, last_seen_at) VALUES (?, ?, 'm', 'm', '[\"text\"]', 1, 0, ?, ?)",
        (model_id, provider_id, now, now),
    )
    raw.execute(
        "INSERT INTO course_task_assignments (course_id, task, model_id) "
        "VALUES (?, 'embeddings', ?)",
        (course_id, model_id),
    )
    raw.execute(
        "INSERT INTO course_task_assignments (course_id, task, model_id) VALUES (?, 'chat', ?)",
        (course_id, model_id),
    )
    raw.execute(
        "INSERT INTO course_default_task_assignments (course_id, requires, model_id) "
        "VALUES (?, 'embeddings', ?)",
        (course_id, model_id),
    )
    raw.execute(
        "INSERT INTO course_default_task_assignments (course_id, requires, model_id) "
        "VALUES (?, 'text', ?)",
        (course_id, model_id),
    )
    raw.commit()
    raw.close()

    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    raw.execute("PRAGMA foreign_keys=ON")
    provider_row = raw.execute(
        "SELECT scope, user_id, keyring_ref FROM providers WHERE id=?", (provider_id,)
    ).fetchone()
    assert provider_row is not None
    assert provider_row[0] == "system"
    assert provider_row[1] is None
    assert provider_row[2] == f"provider:{uuid.UUID(provider_id)}"
    assert _model_fk(raw) and _model_fk(raw)[0][2] == "providers"
    assert raw.execute(
        "SELECT task FROM course_task_assignments WHERE course_id=?", (course_id,)
    ).fetchall() == [("chat",)]
    assert raw.execute(
        "SELECT requires FROM course_default_task_assignments WHERE course_id=?",
        (course_id,),
    ).fetchall() == [("text",)]
    assert {
        "user_task_assignments",
        "user_default_task_assignments",
    } <= {
        row[0]
        for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    user_columns = {row[1] for row in raw.execute("PRAGMA table_info(user_task_assignments)")}
    assert user_columns == {"user_id", "task", "model_id", "fallback_model_id"}

    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO user_task_assignments (user_id, task, model_id) "
            "VALUES (?, 'embeddings', ?)",
            (user_id, model_id),
        )
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO user_default_task_assignments (user_id, requires, model_id) "
            "VALUES (?, 'embeddings', ?)",
            (user_id, model_id),
        )
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO course_task_assignments (course_id, task, model_id) "
            "VALUES (?, 'embeddings', ?)",
            (course_id, model_id),
        )
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO course_default_task_assignments (course_id, requires, model_id) "
            "SELECT ?, 'embeddings', ?",
            (course_id, model_id),
        )
    # Provider scope consistency and per-scope name uniqueness.
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO providers (id, name, type, base_url, keyring_ref, scope, user_id, "
            "enabled, created_at) VALUES (?, 'Legacy provider', 'openai_compatible', "
            "'http://x', 'provider:x', 'system', NULL, 1, ?)",
            (uuid.uuid4().hex, now),
        )
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO providers (id, name, type, base_url, keyring_ref, scope, user_id, "
            "enabled, created_at) VALUES (?, 'Bad', 'openai_compatible', 'http://x', "
            "'provider:x', 'user', NULL, 1, ?)",
            (uuid.uuid4().hex, now),
        )
    user_provider_id = uuid.uuid4().hex
    raw.execute(
        "INSERT INTO providers (id, name, type, base_url, keyring_ref, scope, user_id, "
        "enabled, created_at) VALUES (?, 'Personal', 'openai_compatible', 'http://x', ?, "
        "'user', ?, 1, ?)",
        (
            user_provider_id,
            f"user:{uuid.UUID(user_id)}:provider:{uuid.UUID(user_provider_id)}",
            user_id,
            now,
        ),
    )
    other_user_id = uuid.uuid4().hex
    _insert_minimum(
        raw,
        "users",
        {
            "id": other_user_id,
            "email": "other@study.local",
            "password_hash": "x",
            "full_name": "",
            "is_active": 1,
            "is_admin": 0,
            "failed_login_attempts": 0,
            "token_version": 1,
            "created_at": now,
            "updated_at": now,
        },
    )
    with pytest.raises(sqlite3.IntegrityError):
        raw.execute(
            "INSERT INTO providers (id, name, type, base_url, keyring_ref, scope, user_id, "
            "enabled, created_at) VALUES (?, 'Personal', 'openai_compatible', 'http://x', ?, "
            "'user', ?, 1, ?)",
            (
                uuid.uuid4().hex,
                f"user:{uuid.UUID(user_id)}:provider:{uuid.uuid4()}",
                user_id,
                now,
            ),
        )
    # A different account may reuse the same personal provider name.
    raw.execute(
        "INSERT INTO providers (id, name, type, base_url, keyring_ref, scope, user_id, "
        "enabled, created_at) VALUES (?, 'Personal', 'openai_compatible', 'http://x', ?, "
        "'user', ?, 1, ?)",
        (
            uuid.uuid4().hex,
            f"user:{uuid.UUID(other_user_id)}:provider:{uuid.uuid4()}",
            other_user_id,
            now,
        ),
    )
    personal_model_id = uuid.uuid4().hex
    raw.execute(
        "INSERT INTO models (id, provider_id, external_id, label, caps, enabled, missing, "
        "discovered_at, last_seen_at) VALUES (?, ?, 'personal-model', 'personal-model', "
        "'[\"text\"]', 1, 0, ?, ?)",
        (personal_model_id, user_provider_id, now, now),
    )
    raw.execute(
        "INSERT INTO user_task_assignments (user_id, task, model_id) VALUES (?, 'chat', ?)",
        (user_id, personal_model_id),
    )
    raw.execute(
        "INSERT INTO user_default_task_assignments (user_id, requires, model_id) "
        "VALUES (?, 'text', ?)",
        (user_id, personal_model_id),
    )
    raw.execute(
        "UPDATE course_task_assignments SET model_id = ? WHERE course_id = ? AND task = 'chat'",
        (personal_model_id, course_id),
    )
    raw.commit()
    raw.close()

    command.downgrade(cfg, "0053_study_proposals")
    raw = sqlite3.connect(db_path)
    provider_columns = {row[1] for row in raw.execute("PRAGMA table_info(providers)")}
    assert "scope" not in provider_columns and "user_id" not in provider_columns
    assert raw.execute("SELECT count(*) FROM providers").fetchone()[0] == 1
    # Personal models are deleted explicitly (SQLite FK enforcement is off
    # during migration) and course assignment refs are cleared before drop.
    assert raw.execute("SELECT count(*) FROM models").fetchone()[0] == 1
    assert raw.execute(
        "SELECT model_id FROM course_task_assignments WHERE course_id = ? AND task = 'chat'",
        (course_id,),
    ).fetchone() == (None,)
    assert "task_not_embeddings" not in _table_sql(raw, "course_task_assignments")
    assert "requires_not_embeddings" not in _table_sql(raw, "course_default_task_assignments")
    assert _model_fk(raw) and _model_fk(raw)[0][2] == "providers"
    assert (
        raw.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN "
            "('user_task_assignments', 'user_default_task_assignments')"
        ).fetchone()[0]
        == 0
    )
    raw.close()

    command.upgrade(cfg, "head")
    raw = sqlite3.connect(db_path)
    assert (
        raw.execute("SELECT keyring_ref FROM providers WHERE id=?", (provider_id,)).fetchone()[0]
        == f"provider:{uuid.UUID(provider_id)}"
    )
    assert _model_fk(raw) and _model_fk(raw)[0][2] == "providers"
    raw.close()
