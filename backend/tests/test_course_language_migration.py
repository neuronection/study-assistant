import sqlite3
from pathlib import Path

from alembic.config import Config

from alembic import command


def _cfg(db_path: Path) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def _columns(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as raw:
        return {row[1] for row in raw.execute("PRAGMA table_info(courses)")}


def test_course_language_column_migrates_up_and_down(tmp_path: Path) -> None:
    db_path = tmp_path / "course-language.db"
    cfg = _cfg(db_path)
    command.upgrade(cfg, "0035_drop_legacy_price_source")
    assert "language" not in _columns(db_path)

    command.upgrade(cfg, "0036_course_language")
    assert "language" in _columns(db_path)

    command.downgrade(cfg, "0035_drop_legacy_price_source")
    assert "language" not in _columns(db_path)
