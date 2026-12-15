"""Persona schema migrations 0041/0042 (plan 87b T1).

Proves the up/down/up round-trip, the three idempotent built-ins, both
partial-unique shapes on SQLite, the scope CHECKs, and profile/user erasure
cascades. The PostgreSQL twin of the partial uniques lives in
``test_migrations_postgres.py``.
"""

from __future__ import annotations

import importlib.util
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest
from alembic.config import Config
from migration_head import HEAD_REVISION
from sqlalchemy import create_engine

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


def _seed_user_profile(
    connection: sqlite3.Connection, *, user_id: str, profile_id: str, email: str
) -> None:
    now = datetime.now(UTC).isoformat()
    connection.execute(
        "INSERT INTO users "
        "(id, email, password_hash, full_name, is_active, is_admin, "
        " failed_login_attempts, locked_until, token_version, oidc_issuer, "
        " oidc_subject, created_at, updated_at) "
        "VALUES (?, ?, NULL, '', 1, 0, 0, NULL, 1, NULL, NULL, ?, ?)",
        (user_id, email, now, now),
    )
    connection.execute(
        "INSERT INTO profiles "
        "(id, user_id, name, is_default, color, preferences, created_at, "
        " updated_at, last_used_at) "
        "VALUES (?, ?, 'Default', 1, NULL, NULL, ?, ?, NULL)",
        (profile_id, user_id, now, now),
    )


def _insert_persona(
    connection: sqlite3.Connection,
    *,
    persona_id: str,
    scope: str,
    key: str,
    name: str,
    user_id: str | None = None,
    scope_ref: str | None = None,
    seed_key: str | None = None,
) -> None:
    now = datetime.now(UTC).isoformat()
    connection.execute(
        "INSERT INTO ai_personas "
        "(id, key, seed_key, scope, user_id, scope_ref, name, name_normalized, "
        " description, icon, accent, status, deleted_at, current_version_id, "
        " forked_from_id, copyable, created_by, updated_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 'sparkles', 'neutral', 'published', "
        " NULL, NULL, NULL, 1, NULL, NULL, ?, ?)",
        (
            persona_id,
            key,
            seed_key,
            scope,
            user_id,
            scope_ref,
            name,
            name.casefold(),
            now,
            now,
        ),
    )


def _insert_version(
    connection: sqlite3.Connection,
    *,
    version_id: str,
    persona_id: str,
    version: int = 1,
) -> None:
    now = datetime.now(UTC).isoformat()
    connection.execute(
        "INSERT INTO ai_persona_versions "
        "(id, persona_id, version, default_locale, prompt_template, template_engine, "
        " variables_schema, response_language, language_notes, generation_config, "
        " content_hash, published_at, created_by, created_at) "
        "VALUES (?, ?, ?, 'en', 'Be helpful.', 'restricted', '{}', 'auto', '', "
        " '{}', ?, ?, NULL, ?)",
        (version_id, persona_id, version, "0" * 64, now, now),
    )


def _load_builtins_module() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0042_persona_builtins.py"
    spec = importlib.util.spec_from_file_location("persona_builtins_0042", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_head_seeds_three_builtins_and_a_system_default(tmp_path: Path) -> None:
    db_path = tmp_path / "head.db"
    command.upgrade(_cfg(db_path), "head")

    assert {
        "ai_personas",
        "ai_persona_versions",
        "ai_persona_drafts",
        "ai_persona_locales",
        "ai_persona_tool_rules",
        "ai_persona_skill_defaults",
        "ai_persona_defaults",
        "skill_version_locales",
    } <= _tables(db_path)
    assert {
        "persona_id",
        "revision",
        "name",
        "description",
        "icon",
        "accent",
        "avatar",
        "tags",
        "copyable",
        "version_id",
        "updated_by",
        "created_at",
        "updated_at",
    } <= _columns(db_path, "ai_persona_drafts")
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT COUNT(*) FROM ai_persona_drafts").fetchone()[0] == 0
    assert {"persona_id", "persona_locale"} <= _columns(db_path, "chat_sessions")
    assert {
        "persona_version_id",
        "persona_locale",
        "persona_locale_id",
        "variable_snapshot",
        "bound_tool_keys",
    } <= _columns(db_path, "chat_proposals")
    assert {
        "persona_id",
        "persona_version_id",
        "persona_locale",
        "persona_locale_id",
        "prompt_hash",
        "skill_version_ids",
        "bound_tool_keys",
        "tool_policy_hash",
        "fallback_from",
        "fallback_to",
    } <= _columns(db_path, "ai_interactions")
    assert {
        "default_locale",
        "activation",
        "tool_keys",
        "variables_schema",
        "risk_class",
        "priority",
    } <= _columns(db_path, "skill_versions")

    with sqlite3.connect(db_path) as raw:
        version = raw.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert version == HEAD_REVISION
        rows = raw.execute(
            "SELECT seed_key, name, scope, user_id, scope_ref, current_version_id "
            "FROM ai_personas ORDER BY seed_key"
        ).fetchall()
        assert [row[0] for row in rows] == [
            "study-exam-coach",
            "study-notes-editor",
            "study-tutor",
        ]
        assert all(row[2] == "system" and row[3] is None and row[4] is None for row in rows)
        for seed_key, _name, _scope, _uid_value, _scope_ref, current_version_id in rows:
            versions = raw.execute(
                "SELECT id, version, response_language, template_engine "
                "FROM ai_persona_versions WHERE persona_id = "
                "(SELECT id FROM ai_personas WHERE seed_key = ?)",
                (seed_key,),
            ).fetchall()
            assert len(versions) == 1
            assert versions[0][1:] == (1, "auto", "restricted")
            assert current_version_id == versions[0][0]

        default = raw.execute(
            "SELECT p.seed_key FROM ai_persona_defaults d "
            "JOIN ai_personas p ON p.id = d.persona_id WHERE d.scope = 'system'"
        ).fetchall()
        assert default == [("study-tutor",)]


def test_backfill_keeps_existing_skills_and_chats_unchanged(tmp_path: Path) -> None:
    db_path = tmp_path / "backfill.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0040_audit_event_details")
    user_id, profile_id = _uid(), _uid()
    skill_id, version_id, session_id = _uid(), _uid(), _uid()

    with _connect(db_path) as connection:
        _seed_user_profile(
            connection, user_id=user_id, profile_id=profile_id, email="backfill@test"
        )
        connection.execute(
            "INSERT INTO skills (id, task, key, name, description, is_system) "
            "VALUES (?, 'chat', 'chat.answer', 'Chat answer', NULL, 1)",
            (skill_id,),
        )
        connection.execute(
            "INSERT INTO skill_versions "
            "(id, skill_id, scope_type, scope_ref, version, system_template, "
            " user_template, params, contract, is_active, created_at) "
            "VALUES (?, ?, 'system', NULL, 1, 'Answer from sources.', '', NULL, "
            " NULL, 1, ?)",
            (version_id, skill_id, datetime.now(UTC).isoformat()),
        )
        connection.execute(
            "INSERT INTO chat_sessions "
            "(id, profile_id, course_id, node_id, title, use_embeddings, public_id, "
            " context, mention_registry, active_root_id, quizme, created_at) "
            "VALUES (?, ?, NULL, NULL, 'Old chat', NULL, ?, NULL, NULL, NULL, 0, ?)",
            (
                session_id,
                profile_id,
                str(uuid.uuid4()),
                datetime.now(UTC).isoformat(),
            ),
        )

    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        row = raw.execute(
            "SELECT default_locale, activation, tool_keys, variables_schema, "
            "risk_class, priority, system_template FROM skill_versions WHERE id = ?",
            (version_id,),
        ).fetchone()
        assert row == ("en", "off", "[]", "{}", "read-only", 0, "Answer from sources.")
        persona_columns = raw.execute(
            "SELECT persona_id, persona_locale FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        assert persona_columns == (None, None)


def test_media_tags_migration_up_down_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "media-tags.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0043_auth_step_up_proofs")
    assert "tags" not in _columns(db_path, "ai_personas")

    command.upgrade(cfg, "head")
    assert {"avatar", "tags"} <= _columns(db_path, "ai_personas")
    with sqlite3.connect(db_path) as raw:
        rows = raw.execute("SELECT avatar, tags FROM ai_personas ORDER BY seed_key").fetchall()
        assert len(rows) == 3
        assert all(row == (None, "[]") for row in rows)

    command.downgrade(cfg, "0043_auth_step_up_proofs")
    assert "tags" not in _columns(db_path, "ai_personas")
    assert "avatar" not in _columns(db_path, "ai_personas")
    assert "ai_persona_drafts" not in _tables(db_path)

    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT COUNT(*) FROM ai_personas").fetchone()[0] == 3
        rows = raw.execute("SELECT avatar, tags FROM ai_personas").fetchall()
        assert all(row == (None, "[]") for row in rows)


def test_draft_table_limits_and_legacy_normalization_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "draft-limits.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0044_persona_media_tags")
    first_id, second_id = _uid(), _uid()
    version_id = _uid()
    long_name = "Extremely long legacy persona name that exceeds forty characters"
    with _connect(db_path) as connection:
        now = datetime.now(UTC).isoformat()
        for persona_id, key, name in (
            (first_id, "legacy-one", long_name),
            (second_id, "legacy-two", long_name + " 2"),
        ):
            connection.execute(
                "INSERT INTO ai_personas "
                "(id, key, seed_key, scope, user_id, scope_ref, name, name_normalized, "
                " description, icon, accent, status, deleted_at, current_version_id, "
                " forked_from_id, copyable, created_by, updated_by, created_at, updated_at) "
                "VALUES (?, ?, NULL, 'system', NULL, NULL, ?, ?, ?, 'bogus-icon', "
                " 'bogus-accent', 'draft', NULL, NULL, NULL, 1, NULL, NULL, ?, ?)",
                (
                    persona_id,
                    key,
                    name,
                    name.casefold(),
                    "D" * 180,
                    now,
                    now,
                ),
            )
        connection.execute(
            "INSERT INTO ai_persona_versions "
            "(id, persona_id, version, default_locale, prompt_template, template_engine, "
            " variables_schema, response_language, language_notes, generation_config, "
            " content_hash, published_at, created_by, created_at) "
            "VALUES (?, ?, 1, 'en-US-x-long', 'Hi', 'restricted', '{}', 'en-US-x-long', '', "
            " '{}', ?, NULL, NULL, ?)",
            (version_id, first_id, "0" * 64, now),
        )
        connection.execute(
            "INSERT INTO ai_persona_locales "
            "(id, version_id, locale, revision, name, description, language_notes, "
            " prompt_template, status, source, source_hash, reviewed_by, reviewed_at, "
            " content_hash) VALUES (?, ?, ?, 1, ?, ?, '', NULL, 'published', 'authored', "
            " ?, NULL, NULL, ?)",
            (
                _uid(),
                version_id,
                "de-DE-x-long-locale-code",
                "L" * 90,
                "E" * 200,
                "0" * 64,
                "0" * 64,
            ),
        )

    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        assert "ai_persona_drafts" in _tables(db_path)
        assert raw.execute("SELECT COUNT(*) FROM ai_persona_drafts").fetchone()[0] == 0
        people = raw.execute(
            "SELECT name, name_normalized, description, icon, accent FROM ai_personas "
            "WHERE id IN (?, ?) ORDER BY key",
            (first_id, second_id),
        ).fetchall()
        assert len(people) == 2
        assert all(len(row[0]) <= 40 and len(row[2]) <= 120 for row in people)
        assert len({row[1] for row in people}) == 2
        assert all(row[3] == "sparkles" and row[4] == "neutral" for row in people)
        version = raw.execute(
            "SELECT default_locale, response_language FROM ai_persona_versions WHERE id = ?",
            (version_id,),
        ).fetchone()
        assert version == ("en-US-x-long"[:35], "en-US-x-long"[:35])
        locale = raw.execute(
            "SELECT locale, name, description FROM ai_persona_locales WHERE version_id = ?",
            (version_id,),
        ).fetchone()
        assert len(locale[0]) <= 35 and len(locale[1]) <= 40 and len(locale[2]) <= 120
        raw.execute(
            "INSERT INTO ai_persona_drafts "
            "(id, persona_id, revision, name, name_normalized, description, icon, accent, "
            " avatar, tags, copyable, version_id, updated_by, created_at, updated_at) "
            "VALUES (?, ?, 1, 'Draft', 'draft', '', 'sparkles', 'neutral', NULL, '[]', 1, "
            " ?, NULL, ?, ?)",
            (
                _uid(),
                first_id,
                version_id,
                datetime.now(UTC).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        raw.commit()
        connection = sqlite3.connect(db_path)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("DELETE FROM ai_personas WHERE id = ?", (first_id,))
        connection.commit()
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_persona_drafts WHERE persona_id = ?", (first_id,)
            ).fetchone()[0]
            == 0
        )
        connection.close()

    command.downgrade(cfg, "0044_persona_media_tags")
    assert "ai_persona_drafts" not in _tables(db_path)
    assert "avatar" in _columns(db_path, "ai_personas")
    command.upgrade(cfg, "head")
    assert "ai_persona_drafts" in _tables(db_path)


def test_down_up_round_trip_drops_and_restores_the_persona_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "round-trip.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")

    command.downgrade(cfg, "0041_personas")
    assert "ai_personas" in _tables(db_path)
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT COUNT(*) FROM ai_personas").fetchone()[0] == 0
        assert raw.execute("SELECT COUNT(*) FROM ai_persona_defaults").fetchone()[0] == 0

    command.downgrade(cfg, "0040_audit_event_details")
    assert "ai_personas" not in _tables(db_path)
    assert "skill_version_locales" not in _tables(db_path)
    assert "persona_id" not in _columns(db_path, "chat_sessions")
    assert "persona_id" not in _columns(db_path, "ai_interactions")
    assert "activation" not in _columns(db_path, "skill_versions")

    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        assert raw.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            HEAD_REVISION
        )
        assert raw.execute("SELECT COUNT(*) FROM ai_personas").fetchone()[0] == 3


def test_seed_is_idempotent_and_never_overwrites_an_edited_row(tmp_path: Path) -> None:
    db_path = tmp_path / "seed.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0041_personas")
    module = _load_builtins_module()

    engine = create_engine(f"sqlite:///{db_path}")
    try:
        now = datetime.now(UTC)
        with engine.begin() as connection:
            module._seed(connection, now)
            module._seed(connection, now)
        with sqlite3.connect(db_path) as raw:
            assert raw.execute("SELECT COUNT(*) FROM ai_personas").fetchone()[0] == 3
            raw.execute(
                "UPDATE ai_personas SET name = 'Edited tutor', updated_by = NULL "
                "WHERE seed_key = 'study-tutor'"
            )
            raw.commit()
        with engine.begin() as connection:
            module._seed(connection, now)
        with sqlite3.connect(db_path) as raw:
            assert (
                raw.execute(
                    "SELECT name FROM ai_personas WHERE seed_key = 'study-tutor'"
                ).fetchone()[0]
                == "Edited tutor"
            )
            assert raw.execute("SELECT COUNT(*) FROM ai_personas").fetchone()[0] == 3
    finally:
        engine.dispose()


def test_partial_uniques_and_scope_checks_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "uniques.db"
    command.upgrade(_cfg(db_path), "0041_personas")
    user_a, user_b = _uid(), _uid()
    profile_a, profile_b = _uid(), _uid()

    with _connect(db_path) as connection:
        _seed_user_profile(connection, user_id=user_a, profile_id=profile_a, email="a@test")
        _seed_user_profile(connection, user_id=user_b, profile_id=profile_b, email="b@test")

        _insert_persona(
            connection, persona_id=_uid(), scope="system", key="system-key", name="System one"
        )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_persona(
                connection,
                persona_id=_uid(),
                scope="system",
                key="system-key",
                name="System two",
            )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_persona(
                connection,
                persona_id=_uid(),
                scope="system",
                key="other-key",
                name="System one",
            )

        # A system row cannot carry an owner; a user row cannot omit one.
        with pytest.raises(sqlite3.IntegrityError):
            _insert_persona(
                connection,
                persona_id=_uid(),
                scope="system",
                key="bad-system",
                name="Bad system",
                user_id=user_a,
            )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_persona(
                connection,
                persona_id=_uid(),
                scope="user",
                key="bad-user",
                name="Bad user",
                user_id=user_a,
            )

        _insert_persona(
            connection,
            persona_id=_uid(),
            scope="user",
            key="mine",
            name="Mine",
            user_id=user_a,
            scope_ref=profile_a,
        )
        # Same key/name in another profile is allowed ...
        _insert_persona(
            connection,
            persona_id=_uid(),
            scope="user",
            key="mine",
            name="Mine",
            user_id=user_b,
            scope_ref=profile_b,
        )
        # ... but not twice inside one profile.
        with pytest.raises(sqlite3.IntegrityError):
            _insert_persona(
                connection,
                persona_id=_uid(),
                scope="user",
                key="mine",
                name="Mine",
                user_id=user_a,
                scope_ref=profile_a,
            )


def _insert_default(
    connection: sqlite3.Connection,
    *,
    scope: str,
    persona_id: str,
    user_id: str | None = None,
    scope_ref: str | None = None,
) -> None:
    now = datetime.now(UTC).isoformat()
    connection.execute(
        "INSERT INTO ai_persona_defaults "
        "(id, scope, user_id, scope_ref, persona_id, locked, created_by, created_at) "
        "VALUES (?, ?, ?, ?, ?, 0, NULL, ?)",
        (_uid(), scope, user_id, scope_ref, persona_id, now),
    )


def test_one_default_per_scope_and_profile(tmp_path: Path) -> None:
    db_path = tmp_path / "defaults.db"
    command.upgrade(_cfg(db_path), "0041_personas")
    user_id, profile_id = _uid(), _uid()

    with _connect(db_path) as connection:
        _seed_user_profile(
            connection, user_id=user_id, profile_id=profile_id, email="defaults@test"
        )
        system_id = _uid()
        _insert_persona(connection, persona_id=system_id, scope="system", key="sys", name="Sys")
        _insert_default(connection, scope="system", persona_id=system_id)
        with pytest.raises(sqlite3.IntegrityError):
            _insert_default(connection, scope="system", persona_id=system_id)

        user_persona_id = _uid()
        _insert_persona(
            connection,
            persona_id=user_persona_id,
            scope="user",
            key="mine",
            name="Mine",
            user_id=user_id,
            scope_ref=profile_id,
        )
        _insert_default(
            connection,
            scope="user",
            persona_id=user_persona_id,
            user_id=user_id,
            scope_ref=profile_id,
        )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_default(
                connection,
                scope="user",
                persona_id=user_persona_id,
                user_id=user_id,
                scope_ref=profile_id,
            )


def test_profile_and_user_erasure_cascade(tmp_path: Path) -> None:
    db_path = tmp_path / "erasure.db"
    command.upgrade(_cfg(db_path), "0041_personas")
    user_id, profile_id = _uid(), _uid()

    with _connect(db_path) as connection:
        _seed_user_profile(connection, user_id=user_id, profile_id=profile_id, email="erase@test")
        persona_id, version_id, locale_id = _uid(), _uid(), _uid()
        _insert_persona(
            connection,
            persona_id=persona_id,
            scope="user",
            key="erase-me",
            name="Erase me",
            user_id=user_id,
            scope_ref=profile_id,
        )
        _insert_version(connection, version_id=version_id, persona_id=persona_id)
        connection.execute(
            "INSERT INTO ai_persona_locales "
            "(id, version_id, locale, revision, name, description, language_notes, "
            " prompt_template, status, source, source_hash, reviewed_by, reviewed_at, "
            " content_hash) VALUES (?, ?, 'el', 1, 'Greek', '', '', NULL, 'published', "
            " 'authored', ?, NULL, NULL, ?)",
            (locale_id, version_id, "0" * 64, "0" * 64),
        )
        connection.execute(
            "INSERT INTO ai_persona_tool_rules (id, version_id, tool_key, mode) "
            "VALUES (?, ?, 'READ', 'allow')",
            (_uid(), version_id),
        )
        _insert_default(
            connection,
            scope="user",
            persona_id=persona_id,
            user_id=user_id,
            scope_ref=profile_id,
        )
        session_id = _uid()
        connection.execute(
            "INSERT INTO chat_sessions "
            "(id, profile_id, course_id, node_id, title, use_embeddings, public_id, "
            " context, mention_registry, active_root_id, persona_id, persona_locale, "
            " quizme, created_at) VALUES (?, ?, NULL, NULL, 'Old chat', NULL, ?, NULL, "
            " NULL, NULL, ?, 'el', 0, ?)",
            (
                session_id,
                profile_id,
                str(uuid.uuid4()),
                persona_id,
                datetime.now(UTC).isoformat(),
            ),
        )

        # Deleting the persona keeps the conversation and clears its pin.
        connection.execute("DELETE FROM ai_personas WHERE id = ?", (persona_id,))
        row = connection.execute(
            "SELECT persona_id, persona_locale FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        assert row == (None, "el")
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_persona_versions WHERE id = ?", (version_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_persona_locales WHERE id = ?", (locale_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_persona_tool_rules WHERE version_id = ?",
                (version_id,),
            ).fetchone()[0]
            == 0
        )

        # Profile deletion erases the private persona graph.
        persona_id = _uid()
        version_id = _uid()
        _insert_persona(
            connection,
            persona_id=persona_id,
            scope="user",
            key="profile-erase",
            name="Profile erase",
            user_id=user_id,
            scope_ref=profile_id,
        )
        _insert_version(connection, version_id=version_id, persona_id=persona_id)
        _insert_default(
            connection,
            scope="user",
            persona_id=persona_id,
            user_id=user_id,
            scope_ref=profile_id,
        )
        connection.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_personas WHERE id = ?", (persona_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_persona_versions WHERE id = ?", (version_id,)
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_persona_defaults WHERE persona_id = ?", (persona_id,)
            ).fetchone()[0]
            == 0
        )

        # Account deletion erases the owner's personas too.
        other_profile = _uid()
        connection.execute(
            "INSERT INTO profiles "
            "(id, user_id, name, is_default, color, preferences, created_at, "
            " updated_at, last_used_at) VALUES (?, ?, 'Second', 0, NULL, NULL, ?, ?, NULL)",
            (
                other_profile,
                user_id,
                datetime.now(UTC).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        user_persona = _uid()
        _insert_persona(
            connection,
            persona_id=user_persona,
            scope="user",
            key="user-erase",
            name="User erase",
            user_id=user_id,
            scope_ref=other_profile,
        )
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM ai_personas WHERE id = ?", (user_persona,)
            ).fetchone()[0]
            == 0
        )
