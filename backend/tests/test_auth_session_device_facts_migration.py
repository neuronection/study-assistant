"""Migration 0039 — `auth_sessions` device facts (plan 86d.1).

Proves the head, the portable nullable columns, that pre-existing session rows
read back NULL after the upgrade, and both downgrade round-trips. The model⇄DB
drift wall (`test_model_db_drift.py`) proves the model matches this shape.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from migration_head import HEAD_REVISION

from alembic import command

SESSION_ID = uuid4().hex
USER_ID = uuid4().hex


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _seed_user(db_path: Path, *, email: str = "device@study.local") -> None:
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


def _seed_session(db_path: Path) -> None:
    now = datetime.now(UTC)
    with sqlite3.connect(db_path) as raw:
        raw.execute(
            """
            INSERT INTO auth_sessions
                (id, user_id, refresh_jti_hash, expires_at, absolute_expires_at,
                 revoked_at, client_label, created_at)
            VALUES (?, ?, ?, ?, ?, NULL, 'login', ?)
            """,
            (SESSION_ID, USER_ID, "a" * 64, now, now, now),
        )


def _columns(db_path: Path) -> dict[str, tuple[object, ...]]:
    with sqlite3.connect(db_path) as raw:
        return {row[1]: row for row in raw.execute("PRAGMA table_info(auth_sessions)")}


def test_upgrade_adds_nullable_device_fact_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "upgrade.db"
    command.upgrade(_cfg(db_path), "head")

    with sqlite3.connect(db_path) as raw:
        version = raw.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == HEAD_REVISION == "0039_auth_session_device_facts"

    columns = _columns(db_path)
    assert columns["ip"][2] == "VARCHAR(45)"
    assert columns["user_agent"][2] == "VARCHAR(512)"
    assert columns["last_seen_at"][2] in {"DATETIME", "TIMESTAMP"}
    for name in ("ip", "user_agent", "last_seen_at"):
        assert columns[name][3] == 0  # nullable


def test_pre_existing_rows_read_null(tmp_path: Path) -> None:
    db_path = tmp_path / "old-rows.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0038_user_profile_avatar")
    _seed_user(db_path)
    _seed_session(db_path)

    command.upgrade(cfg, "head")
    with sqlite3.connect(db_path) as raw:
        row = raw.execute(
            "SELECT ip, user_agent, last_seen_at FROM auth_sessions WHERE id = ?",
            (SESSION_ID,),
        ).fetchone()
    assert row == (None, None, None)


def test_downgrade_drops_device_fact_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "downgrade.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "head")
    assert {"ip", "user_agent", "last_seen_at"} <= set(_columns(db_path))

    command.downgrade(cfg, "0038_user_profile_avatar")
    columns = _columns(db_path)
    assert "ip" not in columns
    assert "user_agent" not in columns
    assert "last_seen_at" not in columns

    # Re-upgrade round-trips cleanly (the linear chain stays usable).
    command.upgrade(cfg, "head")
    assert {"ip", "user_agent", "last_seen_at"} <= set(_columns(db_path))
