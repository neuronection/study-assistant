"""Migration 0046 — persona media assets table round-trip."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic.config import Config

from alembic import command


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        return {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def test_persona_media_assets_migration_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "persona-media-assets.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0045_persona_drafts_and_limits")
    assert "ai_persona_media_assets" not in _tables(db_path)

    command.upgrade(cfg, "head")
    assert "ai_persona_media_assets" in _tables(db_path)
    with sqlite3.connect(db_path) as raw:
        columns = {row[1]: row for row in raw.execute("PRAGMA table_info(ai_persona_media_assets)")}
        assert {
            "id",
            "asset_id",
            "kind",
            "owner_user_id",
            "owner_profile_id",
            "blob_sha",
            "thumb_blob_sha",
            "content_type",
            "width",
            "height",
            "thumb_width",
            "thumb_height",
            "bytes",
            "created_at",
        } <= set(columns)
        fk = {
            (row[2], row[3], row[6])
            for row in raw.execute("PRAGMA foreign_key_list(ai_persona_media_assets)")
        }
        assert ("users", "owner_user_id", "CASCADE") in fk
        assert ("profiles", "owner_profile_id", "SET NULL") in fk
        assert ("blobs", "blob_sha", "RESTRICT") in fk
        assert ("blobs", "thumb_blob_sha", "RESTRICT") in fk

    command.downgrade(cfg, "0045_persona_drafts_and_limits")
    assert "ai_persona_media_assets" not in _tables(db_path)
    command.upgrade(cfg, "head")
    assert "ai_persona_media_assets" in _tables(db_path)
