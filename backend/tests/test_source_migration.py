import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic.config import Config

from alembic import command
from app.domain.models import (
    Course,
    DocumentAnchor,
    Material,
    Profile,
    SourceRevision,
    SourceUnit,
    StudyEvidence,
    User,
)
from app.storage.db import make_engine, make_session_factory


def _cfg(db_path: Path) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return config


def _raw_ids(engine: sa.Engine) -> tuple[str, str]:
    with engine.connect() as conn:
        row = conn.execute(sa.text("SELECT id, profile_id FROM materials LIMIT 1")).one()
        return str(row[0]), str(row[1])


def _insert_reflected(
    engine: sa.Engine,
    table_name: str,
    values: dict[str, Any],
) -> None:
    metadata = sa.MetaData()
    table = sa.Table(table_name, metadata, autoload_with=engine)
    with engine.begin() as conn:
        conn.execute(table.insert().values(**values))


def _columns(engine: sa.Engine, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns(table)}


def _index_names(engine: sa.Engine, table: str) -> set[str]:
    return {
        str(index["name"])
        for index in sa.inspect(engine).get_indexes(table)
        if index["name"] is not None
    }


def _foreign_keys(engine: sa.Engine, table: str) -> set[str]:
    return {fk["referred_table"] for fk in sa.inspect(engine).get_foreign_keys(table)}


def _check_bodies(engine: sa.Engine, table: str) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT sql FROM sqlite_master WHERE type='table' AND name=:table"),
            {"table": table},
        ).all()
    sql = str(rows[0][0]) if rows else ""
    return {"sql": sql}


def test_upgrade_prior_0050_copy_downgrade_order_mapping_index_preserved_and_round_trip_sqlite(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "prior-0050.db"
    config = _cfg(db_path)
    command.upgrade(config, "0050_operation_ledger_expires_at")
    engine = make_engine(db_path)
    factory = make_session_factory(engine)
    now = datetime.now(UTC)
    with factory() as session:
        user = User(email="migration@test.local", password_hash=None)
        session.add(user)
        session.flush()
        profile = Profile(user_id=user.id, name="Default", is_default=True)
        session.add(profile)
        session.flush()
        course = Course(profile_id=profile.id, title="Migration")
        session.add(course)
        session.flush()
        material = Material(
            profile_id=profile.id,
            course_id=course.id,
            kind="md",
            title="Existing notes",
            filename="notes.md",
            status="ready",
        )
        session.add(material)
        session.commit()
        profile_id = profile.id
        course_id = course.id

    raw_material_id, raw_profile_id = _raw_ids(engine)
    anchor_id = str(uuid.uuid4())
    _insert_reflected(
        engine,
        "document_anchors",
        {
            "id": anchor_id,
            "profile_id": raw_profile_id,
            "material_id": raw_material_id,
            "anchor_kind": "card_ref",
            "payload": {"exercise_id": "legacy-exercise"},
            "color": "yellow",
            "source": "user",
            "created_at": now,
            "updated_at": now,
        },
    )
    malformed_evidence_id = str(uuid.uuid4())
    orphan_evidence_id = str(uuid.uuid4())
    for evidence_id, revision_value in (
        (malformed_evidence_id, "not-a-uuid"),
        (orphan_evidence_id, str(uuid.uuid4())),
    ):
        _insert_reflected(
            engine,
            "study_evidence",
            {
                "id": evidence_id,
                "profile_id": raw_profile_id,
                "material_id": raw_material_id,
                "anchor_id": anchor_id,
                "revision_id": revision_value,
                "evidence_kind": "material",
                "safe_label": "Existing evidence",
                "retention": "excerpt",
                "quote": "keep me",
                "locator_schema_version": 1,
                "locator": {
                    "coordinate_space": "chunk",
                    "chunk_id": "chunk-1",
                    "start": 0,
                    "end": 4,
                },
                "created_via": "study_ui",
                "created_at": now,
            },
        )
    engine.dispose()

    command.upgrade(config, "head")
    engine = make_engine(db_path)
    try:
        assert {"source_revisions", "source_units"} <= set(sa.inspect(engine).get_table_names())
        assert {"quote_mac", "mac_key_version"} <= _columns(engine, "document_anchors")
        assert "source_revisions" in _foreign_keys(engine, "study_evidence")
        assert "ix_study_evidence_revision_id" in _index_names(engine, "study_evidence")
        with engine.connect() as conn:
            evidence_rows = conn.execute(
                sa.text("SELECT revision_id, locator FROM study_evidence")
            ).all()
        assert len(evidence_rows) == 2
        assert all(row[0] is None for row in evidence_rows)
        assert json.loads(evidence_rows[0][1])["coordinate_space"] == "chunk"

        # Widen checks: code/notebook materials and source anchor kinds insert.
        factory = make_session_factory(engine)
        with factory() as session:
            course_row = session.get(Course, course_id)
            assert course_row is not None
            code_material = Material(
                profile_id=profile_id,
                course_id=course_id,
                kind="code",
                title="Algorithm",
                filename="algorithm.py",
                status="ready",
            )
            notebook_material = Material(
                profile_id=profile_id,
                course_id=course_id,
                kind="notebook",
                title="Notebook",
                filename="lesson.ipynb",
                status="ready",
            )
            session.add_all([code_material, notebook_material])
            session.flush()
            blob_sha = "a" * 64
            session.execute(
                sa.text(
                    "INSERT INTO blobs (sha256, rel_path, size, created_at) "
                    "VALUES (:sha, 'aa/aa/aa', 5, :created_at)"
                ),
                {"sha": blob_sha, "created_at": now},
            )
            revision = SourceRevision(
                profile_id=profile_id,
                material_id=code_material.id,
                revision_key="rev-1",
                original_blob_sha=blob_sha,
                format_id="code",
                projector_version="1",
                projection_status="ready",
                truncated=False,
            )
            session.add(revision)
            session.flush()
            digest = hashlib.sha256(b"print").hexdigest()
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
                "revision_key": "rev-1",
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
            v2_evidence = StudyEvidence(
                profile_id=profile_id,
                material_id=code_material.id,
                anchor_id=code_anchor.id,
                revision_id=revision.id,
                evidence_kind="material",
                format_id="code",
                safe_label="algorithm.py:1",
                quote="print",
                locator_schema_version=2,
                locator=source_payload,
            )
            session.add(v2_evidence)
            session.commit()

        command.downgrade(config, "0050_operation_ledger_expires_at")
        assert "source_revisions" not in sa.inspect(engine).get_table_names()
        assert "source_units" not in sa.inspect(engine).get_table_names()
        assert "quote_mac" not in _columns(engine, "document_anchors")
        assert "mac_key_version" not in _columns(engine, "document_anchors")
        assert "source_revisions" not in _foreign_keys(engine, "study_evidence")
        assert "ix_study_evidence_revision_id" in _index_names(engine, "study_evidence")
        with engine.connect() as conn:
            kinds = {
                str(row[0]): (str(row[1]), str(row[2]))
                for row in conn.execute(sa.text("SELECT id, kind, status FROM materials")).all()
            }
            anchors = (
                conn.execute(sa.text("SELECT anchor_kind FROM document_anchors")).scalars().all()
            )
            evidence = conn.execute(
                sa.text("SELECT revision_id, locator_schema_version, locator FROM study_evidence")
            ).all()
        assert len(kinds) >= 3
        assert all(value[0] not in ("code", "notebook") for value in kinds.values())
        assert sorted(anchors) == ["card_ref"]
        assert any(row[0] is not None and str(row[0]) for row in evidence)
        assert (
            json.loads(next(row[2] for row in evidence if row[1] == 1))["coordinate_space"]
            == "chunk"
        )

        materials_sql = _check_bodies(engine, "materials")["sql"]
        anchors_sql = _check_bodies(engine, "document_anchors")["sql"]
        assert "'code'" not in materials_sql
        assert "'cell_range'" not in anchors_sql

        command.upgrade(config, "head")
        assert "source_revisions" in sa.inspect(engine).get_table_names()
        with engine.connect() as conn:
            assert (
                conn.execute(
                    sa.text("SELECT count(*) FROM study_evidence WHERE revision_id IS NOT NULL")
                ).scalar()
                == 0
            )
    finally:
        engine.dispose()
