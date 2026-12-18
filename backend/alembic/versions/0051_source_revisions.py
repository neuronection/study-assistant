"""Source revisions, units, evidence revision FK and source anchors (plan 118).

Adds the immutable ``source_revisions`` record, the deterministic
``source_units`` operational projection, ``materials UNIQUE (id, profile_id)``
for the profile-scoped revision FK, the ``study_evidence.revision_id`` FK
(keeping the pre-existing index untouched), ``document_anchors`` keying MAC
columns, the source anchor kinds and the widened material kinds.

Revision ID: 0051_source_revisions
Revises: 0050_operation_ledger_expires_at
Create Date: 2026-12-18
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0051_source_revisions"
down_revision: str | None = "0050_operation_ledger_expires_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MATERIAL_KINDS = (
    "pdf",
    "image",
    "md",
    "txt",
    "doc",
    "docx",
    "pptx",
    "epub",
    "html",
    "audio",
    "video",
    "link",
    "code",
    "notebook",
)
PRIOR_MATERIAL_KINDS = (
    "pdf",
    "image",
    "md",
    "txt",
    "doc",
    "docx",
    "pptx",
    "epub",
    "html",
    "audio",
    "video",
    "link",
)
ANCHOR_KINDS = (
    "text_range",
    "pdf_quad",
    "image_region",
    "time_range",
    "transcript_span",
    "card_ref",
    "code_range",
    "cell_range",
)
PRIOR_ANCHOR_KINDS = (
    "text_range",
    "pdf_quad",
    "image_region",
    "time_range",
    "transcript_span",
    "card_ref",
)
SOURCE_FORMATS = ("code", "notebook")
PROJECTION_STATUSES = ("pending", "ready", "refused")
REFUSAL_CODES = (
    "unsupported_format",
    "file_too_large",
    "binary_or_undecodable",
    "unsafe_text",
    "malformed_notebook",
    "duplicate_key",
    "depth_exceeded",
    "too_many_cells",
    "cell_too_large",
    "line_index_exceeded",
    "projected_too_large",
    "notebook_timeout",
    "projection_failed",
)
SOURCE_UNIT_KINDS = ("code", "notebook_code", "notebook_markdown", "notebook_raw")
STUDY_EVIDENCE_REVISION_INDEX = "ix_study_evidence_revision_id"


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _ensure_study_evidence_revision_index() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    names = {index["name"] for index in inspector.get_indexes("study_evidence")}
    if STUDY_EVIDENCE_REVISION_INDEX not in names:
        op.create_index(
            STUDY_EVIDENCE_REVISION_INDEX,
            "study_evidence",
            ["revision_id"],
            unique=False,
        )


def upgrade() -> None:
    recreate = _recreate_mode()

    # 1. materials gains UNIQUE (id, profile_id) before the composite FK.
    with op.batch_alter_table("materials", recreate=recreate) as batch:
        batch.create_unique_constraint("uq_materials_id_profile", ["id", "profile_id"])
        batch.drop_constraint("kind_allowed", type_="check")
        batch.create_check_constraint("kind_allowed", f"kind IN ({_values(MATERIAL_KINDS)})")

    # 2. source_revisions record.
    op.create_table(
        "source_revisions",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("material_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("revision_key", sa.String(length=128), nullable=False),
        sa.Column("original_blob_sha", sa.String(length=64), nullable=True),
        sa.Column("format_id", sa.String(length=20), nullable=False),
        sa.Column("projector_version", sa.String(length=20), nullable=False),
        sa.Column(
            "projection_status",
            sa.String(length=20),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("refusal_code", sa.String(length=40), nullable=True),
        sa.Column(
            "truncated",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_source_revisions_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["material_id", "profile_id"],
            ["materials.id", "materials.profile_id"],
            ondelete="CASCADE",
            name="fk_source_revisions_material_profile",
        ),
        sa.ForeignKeyConstraint(
            ["original_blob_sha"],
            ["blobs.sha256"],
            ondelete="RESTRICT",
            name="fk_source_revisions_original_blob_sha",
        ),
        sa.UniqueConstraint(
            "material_id",
            "revision_key",
            "projector_version",
            name="uq_source_revisions_material_revision_projector",
        ),
        sa.UniqueConstraint("id", "profile_id", name="uq_source_revisions_id_profile"),
        sa.CheckConstraint("revision_key <> ''", name="revision_key_nonempty"),
        sa.CheckConstraint("projector_version <> ''", name="projector_version_nonempty"),
        sa.CheckConstraint(
            "(projection_status = 'refused' AND refusal_code IS NOT NULL) OR "
            "(projection_status != 'refused' AND refusal_code IS NULL)",
            name="refusal_code_matches_status",
        ),
        sa.CheckConstraint(
            f"format_id IN ({_values(SOURCE_FORMATS)})",
            name="format_id_allowed",
        ),
        sa.CheckConstraint(
            f"projection_status IN ({_values(PROJECTION_STATUSES)})",
            name="projection_status_allowed",
        ),
        sa.CheckConstraint(
            f"refusal_code IS NULL OR refusal_code IN ({_values(REFUSAL_CODES)})",
            name="refusal_code_allowed",
        ),
    )
    op.create_index("ix_source_revisions_profile_id", "source_revisions", ["profile_id"])
    op.create_index(
        "ix_source_revisions_material_created",
        "source_revisions",
        ["material_id", "created_at"],
    )

    # 3. source_units operational projection.
    op.create_table(
        "source_units",
        sa.Column("revision_id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("unit_key", sa.String(length=64), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("byte_length", sa.Integer(), nullable=False),
        sa.Column("source_digest", sa.String(length=64), nullable=False),
        sa.Column("line_starts", sa.JSON(), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("enrichment", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_source_units_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "profile_id"],
            ["source_revisions.id", "source_revisions.profile_id"],
            ondelete="CASCADE",
            name="fk_source_units_revision_profile",
        ),
        sa.UniqueConstraint("revision_id", "ordinal", name="uq_source_units_revision_ordinal"),
        sa.CheckConstraint("unit_key <> ''", name="unit_key_nonempty"),
        sa.CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        sa.CheckConstraint("byte_length >= 0", name="byte_length_nonnegative"),
        sa.CheckConstraint("line_count >= 0", name="line_count_nonnegative"),
        sa.CheckConstraint(
            f"kind IN ({_values(SOURCE_UNIT_KINDS)})",
            name="kind_allowed",
        ),
    )
    op.create_index("ix_source_units_profile_id", "source_units", ["profile_id"])

    # 4. study_evidence.revision_id FK; orphan/unparseable pins are cleared
    # first (there was no revision table before this revision).
    op.execute(
        sa.text("UPDATE study_evidence SET revision_id = NULL WHERE revision_id IS NOT NULL")
    )
    with op.batch_alter_table("study_evidence", recreate=recreate) as batch:
        batch.create_foreign_key(
            "fk_study_evidence_revision_id",
            "source_revisions",
            ["revision_id"],
            ["id"],
            ondelete="SET NULL",
        )
    _ensure_study_evidence_revision_index()

    # 5. document_anchors keying columns and source anchor kinds.
    with op.batch_alter_table("document_anchors", recreate=recreate) as batch:
        batch.add_column(sa.Column("quote_mac", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("mac_key_version", sa.String(length=20), nullable=True))
        batch.drop_constraint("anchor_kind_allowed", type_="check")
        batch.create_check_constraint(
            "anchor_kind_allowed",
            f"anchor_kind IN ({_values(ANCHOR_KINDS)})",
        )


def downgrade() -> None:
    recreate = _recreate_mode()

    # 1. Drop the evidence revision FK, keeping ix_study_evidence_revision_id.
    with op.batch_alter_table("study_evidence", recreate=recreate) as batch:
        batch.drop_constraint("fk_study_evidence_revision_id", type_="foreignkey")
    _ensure_study_evidence_revision_index()

    # 2. Lossy mapping before restoring the narrowed closed sets.
    op.execute(
        sa.text(
            "UPDATE materials SET kind = 'txt', status = 'missing' "
            "WHERE kind IN ('code', 'notebook')"
        )
    )
    op.execute(
        sa.text("DELETE FROM document_anchors WHERE anchor_kind IN ('code_range', 'cell_range')")
    )
    with op.batch_alter_table("materials", recreate=recreate) as batch:
        batch.drop_constraint("kind_allowed", type_="check")
        batch.create_check_constraint(
            "kind_allowed",
            f"kind IN ({_values(PRIOR_MATERIAL_KINDS)})",
        )
    with op.batch_alter_table("document_anchors", recreate=recreate) as batch:
        batch.drop_constraint("anchor_kind_allowed", type_="check")
        batch.create_check_constraint(
            "anchor_kind_allowed",
            f"anchor_kind IN ({_values(PRIOR_ANCHOR_KINDS)})",
        )

    # 3. Drop anchor keying columns.
    with op.batch_alter_table("document_anchors", recreate=recreate) as batch:
        batch.drop_column("quote_mac")
        batch.drop_column("mac_key_version")

    # 4. Drop units, revisions, then the materials profile unique key.
    op.drop_table("source_units")
    op.drop_table("source_revisions")
    with op.batch_alter_table("materials", recreate=recreate) as batch:
        batch.drop_constraint("uq_materials_id_profile", type_="unique")
