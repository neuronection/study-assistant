"""Migrations 0037/0038 — account profiles, links and the avatar reference.

Proves the head, the portable columns, the FK cascades, the backfill with a
non-null timestamp, the avatar columns/FK, and both downgrade round-trips.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from migration_head import HEAD_REVISION

from alembic import command

USER_ID = uuid4().hex


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _seed_user(db_path: Path, *, email: str = "migrate@study.local") -> None:
    now = datetime.now(UTC)
    with sqlite3.connect(db_path) as raw:
        raw.execute(
            """
            INSERT INTO users
                (id, email, password_hash, full_name, is_active, is_admin,
                 failed_login_attempts, locked_until, token_version,
                 oidc_issuer, oidc_subject, created_at, updated_at)
            VALUES (?, ?, NULL, '', 1, 0, 0, NULL, 1, NULL, NULL, ?, ?)
            """,
            (USER_ID, email, now, now),
        )


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as raw:
        return {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_head_is_user_profile_avatar(tmp_path: Path) -> None:
    db_path = tmp_path / "head.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        version = raw.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == HEAD_REVISION == "0039_auth_session_device_facts"
    assert {"user_profiles", "user_profile_links"} <= _tables(db_path)


def test_user_profiles_shape_and_cascade(tmp_path: Path) -> None:
    db_path = tmp_path / "shape.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0037_user_profiles")
    _seed_user(db_path)

    with sqlite3.connect(db_path) as raw:
        columns = {row[1]: row for row in raw.execute("PRAGMA table_info(user_profiles)")}
        assert set(columns) == {
            "user_id",
            "display_name",
            "bio",
            "timezone",
            "details",
            "created_at",
            "updated_at",
        }
        assert columns["user_id"][5] == 1  # PK
        assert columns["bio"][3] == 1  # NOT NULL
        assert columns["details"][3] == 1  # NOT NULL
        assert "schema_version" not in columns

        fk = {
            (row[2], row[3], row[6])
            for row in raw.execute("PRAGMA foreign_key_list(user_profiles)")
        }
        assert ("users", "user_id", "CASCADE") in fk

        link_fk = {
            (row[2], row[3], row[6])
            for row in raw.execute("PRAGMA foreign_key_list(user_profile_links)")
        }
        assert ("user_profiles", "user_profile_id", "CASCADE") in link_fk


def test_backfill_creates_one_profile_per_user(tmp_path: Path) -> None:
    db_path = tmp_path / "backfill.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0036_course_language")
    _seed_user(db_path)
    command.upgrade(cfg, "0037_user_profiles")

    with sqlite3.connect(db_path) as raw:
        row = raw.execute(
            "SELECT bio, details, created_at, updated_at FROM user_profiles WHERE user_id = ?",
            (USER_ID,),
        ).fetchone()
    assert row is not None
    bio, details, created_at, updated_at = row
    assert bio == ""
    assert json.loads(details) == {"schemaVersion": 1, "product": "study"}
    assert created_at is not None
    assert updated_at is not None


def test_deleting_a_user_cascades_profile_and_links(tmp_path: Path) -> None:
    db_path = tmp_path / "cascade.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0036_course_language")
    _seed_user(db_path, email="cascade@study.local")
    command.upgrade(cfg, "0037_user_profiles")

    with sqlite3.connect(db_path) as raw:
        raw.execute("PRAGMA foreign_keys=ON")
        now = datetime.now(UTC)
        raw.execute(
            """
            INSERT INTO user_profile_links
                (id, user_profile_id, kind, url, label, sort_order,
                 created_at, updated_at)
            VALUES (?, ?, 'github', 'https://github.com/cascade', 'GitHub', 0, ?, ?)
            """,
            (uuid4().hex, USER_ID, now, now),
        )
        raw.execute("DELETE FROM users WHERE id = ?", (USER_ID,))
        raw.commit()
        assert (
            raw.execute(
                "SELECT COUNT(*) FROM user_profiles WHERE user_id = ?", (USER_ID,)
            ).fetchone()[0]
            == 0
        )
        assert (
            raw.execute(
                "SELECT COUNT(*) FROM user_profile_links WHERE user_profile_id = ?",
                (USER_ID,),
            ).fetchone()[0]
            == 0
        )


def test_downgrade_drops_both_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "downgrade.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0037_user_profiles")
    assert {"user_profiles", "user_profile_links"} <= _tables(db_path)

    command.downgrade(cfg, "0036_course_language")
    tables = _tables(db_path)
    assert "user_profiles" not in tables
    assert "user_profile_links" not in tables


def test_avatar_columns_and_restrict_fk(tmp_path: Path) -> None:
    db_path = tmp_path / "avatar-shape.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    _seed_user(db_path)

    with sqlite3.connect(db_path) as raw:
        columns = {row[1]: row for row in raw.execute("PRAGMA table_info(user_profiles)")}
        assert "avatar_sha" in columns
        assert "avatar_updated_at" in columns
        assert columns["avatar_sha"][3] == 0  # nullable
        assert columns["avatar_updated_at"][3] == 0  # nullable
        fk = {
            (row[2], row[3], row[6])
            for row in raw.execute("PRAGMA foreign_key_list(user_profiles)")
        }
        assert ("blobs", "avatar_sha", "RESTRICT") in fk


def test_avatar_downgrade_drops_fk_and_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "avatar-downgrade.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")

    command.downgrade(cfg, "0037_user_profiles")
    with sqlite3.connect(db_path) as raw:
        columns = {row[1] for row in raw.execute("PRAGMA table_info(user_profiles)")}
    assert "avatar_sha" not in columns
    assert "avatar_updated_at" not in columns
