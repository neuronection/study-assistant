"""Migration round-trip for plan 243 H1A study proposals (SQLite twin)."""

from __future__ import annotations

from alembic.config import Config
from sqlalchemy import create_engine, inspect

from alembic import command

PROPOSAL_TABLES = {"study_proposals", "study_proposal_evidence"}


def test_migration_0053_study_proposals_round_trip(tmp_path: object) -> None:
    from pathlib import Path

    base = Path(str(tmp_path))
    db_path = base / "study-proposals.sqlite3"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert tables >= PROPOSAL_TABLES
        proposal_columns = {column["name"] for column in inspector.get_columns("study_proposals")}
        assert {
            "id",
            "profile_id",
            "binding_id",
            "client_id",
            "client_kind",
            "created_via",
            "kind",
            "status",
            "client_operation_id",
            "request_digest",
            "payload",
            "course_id",
            "node_id",
            "evidence_count",
            "evidence_digest",
            "expires_at",
            "result_kind",
            "result_id",
            "stale_reason",
            "decided_at",
            "created_at",
            "updated_at",
        } <= proposal_columns
        link_columns = {
            column["name"] for column in inspector.get_columns("study_proposal_evidence")
        }
        assert {
            "id",
            "profile_id",
            "proposal_id",
            "evidence_id",
            "ordinal",
            "handle",
            "retention",
        } <= link_columns
        indexes = {
            index["name"] for table in PROPOSAL_TABLES for index in inspector.get_indexes(table)
        }
        assert {
            "uq_study_proposals_binding_operation",
            "uq_study_proposal_evidence_proposal_ordinal",
            "uq_study_proposal_evidence_proposal_evidence",
            "uq_study_proposal_evidence_proposal_handle",
        } <= indexes
    finally:
        engine.dispose()

    command.downgrade(config, "0052_mcp_bindings")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        tables = set(inspect(engine).get_table_names())
        assert PROPOSAL_TABLES.isdisjoint(tables)
        assert {
            "mcp_bindings",
            "mcp_grants",
            "study_evidence",
            "courses",
        } <= tables
    finally:
        engine.dispose()

    command.downgrade(config, "0051_source_revisions")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        tables = set(inspect(engine).get_table_names())
        assert PROPOSAL_TABLES.isdisjoint(tables)
        assert "mcp_bindings" not in tables
        assert "study_evidence" in tables
    finally:
        engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        tables = set(inspect(engine).get_table_names())
        assert tables >= PROPOSAL_TABLES
        assert "mcp_bindings" in tables
    finally:
        engine.dispose()
