"""`audit_events.details` migration (plan 88b adoption)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic.config import Config
from migration_head import HEAD_REVISION

from alembic import command


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def test_head_adds_nullable_audit_details(tmp_path: Path) -> None:
    db_path = tmp_path / "audit_details.db"
    command.upgrade(_cfg(db_path), "head")
    with sqlite3.connect(db_path) as raw:
        version = raw.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        columns = {row[1]: row for row in raw.execute("PRAGMA table_info(audit_events)")}
    assert version == HEAD_REVISION
    assert columns["details"][2] == "JSON"
    assert columns["details"][3] == 0  # notnull = 0
