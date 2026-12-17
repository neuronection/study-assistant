"""Canonical study evidence, typed links and operation ledger (plan 115 S1).

Revision ID: 0047_study_evidence
Revises: 0046_persona_media_assets
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0047_study_evidence"
down_revision: str | None = "0046_persona_media_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    with op.batch_alter_table("notes", recreate=_recreate_mode()) as batch:
        batch.create_unique_constraint("uq_notes_id_profile", ["id", "profile_id"])
    with op.batch_alter_table("exercises", recreate=_recreate_mode()) as batch:
        batch.create_unique_constraint("uq_exercises_id_profile", ["id", "profile_id"])
    with op.batch_alter_table("chat_sessions", recreate=_recreate_mode()) as batch:
        batch.create_unique_constraint("uq_chat_sessions_id_profile", ["id", "profile_id"])
    with op.batch_alter_table("chat_messages", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.create_foreign_key(
            "fk_chat_messages_profile_id",
            "profiles",
            ["profile_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_foreign_key(
            "fk_chat_messages_session_profile",
            "chat_sessions",
            ["session_id", "profile_id"],
            ["id", "profile_id"],
            ondelete="CASCADE",
        )
        batch.create_unique_constraint("uq_chat_messages_id_profile", ["id", "profile_id"])
        batch.create_index("ix_chat_messages_profile_id", ["profile_id"])
    op.execute(
        sa.text(
            "UPDATE chat_messages SET profile_id = ("
            "SELECT chat_sessions.profile_id FROM chat_sessions "
            "WHERE chat_sessions.id = chat_messages.session_id"
            ") WHERE profile_id IS NULL"
        )
    )

    op.create_table(
        "study_evidence",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("material_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("note_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("anchor_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("revision_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("evidence_kind", sa.String(length=20), nullable=False),
        sa.Column("format_id", sa.String(length=40), nullable=True),
        sa.Column("safe_label", sa.String(length=300), nullable=False),
        sa.Column("retention", sa.String(length=20), nullable=False, server_default="excerpt"),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("quote_mac", sa.String(length=64), nullable=True),
        sa.Column("mac_key_version", sa.String(length=20), nullable=True),
        sa.Column(
            "locator_schema_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("locator", _JSON, nullable=True),
        sa.Column("verification_state", sa.String(length=20), nullable=True),
        sa.Column(
            "created_via",
            sa.String(length=30),
            nullable=False,
            server_default="study_ui",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_study_evidence_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["material_id"],
            ["materials.id"],
            ondelete="SET NULL",
            name="fk_study_evidence_material_id",
        ),
        sa.ForeignKeyConstraint(
            ["note_id"],
            ["notes.id"],
            ondelete="SET NULL",
            name="fk_study_evidence_note_id",
        ),
        sa.ForeignKeyConstraint(
            ["anchor_id"],
            ["document_anchors.id"],
            ondelete="SET NULL",
            name="fk_study_evidence_anchor_id",
        ),
        sa.CheckConstraint(
            "evidence_kind IN ('material', 'note', 'paste', 'receipt', 'attachment')",
            name="evidence_kind_allowed",
        ),
        sa.CheckConstraint(
            "retention IN ('excerpt', 'reference_only', 'redacted')",
            name="retention_allowed",
        ),
        sa.CheckConstraint(
            "verification_state IS NULL OR "
            "verification_state IN ('exact', 'normalized', 'unverified')",
            name="verification_state_allowed",
        ),
        sa.CheckConstraint(
            "created_via IN ('study_ui', 'desktop', 'external_harness')",
            name="created_via_allowed",
        ),
        sa.CheckConstraint("safe_label <> ''", name="safe_label_nonempty"),
        sa.CheckConstraint(
            "(evidence_kind != 'paste' OR "
            "(material_id IS NULL AND note_id IS NULL AND anchor_id IS NULL "
            "AND revision_id IS NULL)) AND "
            "(material_id IS NULL OR note_id IS NULL) AND "
            "(evidence_kind != 'note' OR "
            "(material_id IS NULL AND anchor_id IS NULL AND revision_id IS NULL)) AND "
            "(evidence_kind != 'material' OR note_id IS NULL)",
            name="target_kind_consistent",
        ),
        sa.CheckConstraint(
            "retention != 'reference_only' OR quote IS NULL",
            name="reference_only_quote_null",
        ),
        sa.CheckConstraint(
            "retention != 'redacted' OR locator IS NULL",
            name="redacted_locator_null",
        ),
        sa.CheckConstraint(
            "retention != 'redacted' OR quote IS NULL",
            name="redacted_quote_null",
        ),
        sa.CheckConstraint(
            "retention != 'redacted' OR quote_mac IS NULL",
            name="redacted_quote_mac_null",
        ),
        sa.UniqueConstraint("id", "profile_id", name="uq_study_evidence_id_profile"),
    )
    for name, columns in (
        ("ix_study_evidence_profile_id", ["profile_id"]),
        ("ix_study_evidence_profile_created", ["profile_id", "created_at"]),
        ("ix_study_evidence_profile_kind", ["profile_id", "evidence_kind"]),
        ("ix_study_evidence_material_id", ["material_id"]),
        ("ix_study_evidence_note_id", ["note_id"]),
        ("ix_study_evidence_anchor_id", ["anchor_id"]),
        ("ix_study_evidence_revision_id", ["revision_id"]),
    ):
        op.create_index(name, "study_evidence", columns)

    op.create_table(
        "chat_message_evidence",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("message_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("evidence_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("handle", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_chat_message_evidence_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["message_id", "profile_id"],
            ["chat_messages.id", "chat_messages.profile_id"],
            ondelete="CASCADE",
            name="fk_chat_message_evidence_message_profile",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_chat_message_evidence_evidence_profile",
        ),
        sa.CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        sa.CheckConstraint("handle <> ''", name="handle_nonempty"),
    )
    for name, columns in (
        ("ix_chat_message_evidence_profile_id", ["profile_id"]),
        ("ix_chat_message_evidence_message_id", ["message_id"]),
        ("ix_chat_message_evidence_evidence_id", ["evidence_id"]),
    ):
        op.create_index(name, "chat_message_evidence", columns)
    op.create_index(
        "uq_chat_message_evidence_message_ordinal",
        "chat_message_evidence",
        ["message_id", "ordinal"],
        unique=True,
    )
    op.create_index(
        "uq_chat_message_evidence_message_evidence",
        "chat_message_evidence",
        ["message_id", "evidence_id"],
        unique=True,
    )
    op.create_index(
        "uq_chat_message_evidence_message_handle",
        "chat_message_evidence",
        ["message_id", "handle"],
        unique=True,
    )

    op.create_table(
        "note_evidence",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("note_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("evidence_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("handle", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_note_evidence_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["note_id", "profile_id"],
            ["notes.id", "notes.profile_id"],
            ondelete="CASCADE",
            name="fk_note_evidence_note_profile",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_note_evidence_evidence_profile",
        ),
        sa.CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        sa.CheckConstraint("handle <> ''", name="handle_nonempty"),
    )
    for name, columns in (
        ("ix_note_evidence_profile_id", ["profile_id"]),
        ("ix_note_evidence_note_id", ["note_id"]),
        ("ix_note_evidence_evidence_id", ["evidence_id"]),
    ):
        op.create_index(name, "note_evidence", columns)
    op.create_index(
        "uq_note_evidence_note_ordinal",
        "note_evidence",
        ["note_id", "ordinal"],
        unique=True,
    )
    op.create_index(
        "uq_note_evidence_note_evidence",
        "note_evidence",
        ["note_id", "evidence_id"],
        unique=True,
    )
    op.create_index(
        "uq_note_evidence_note_handle",
        "note_evidence",
        ["note_id", "handle"],
        unique=True,
    )

    op.create_table(
        "card_evidence",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("card_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("evidence_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("handle", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_card_evidence_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["card_id", "profile_id"],
            ["exercises.id", "exercises.profile_id"],
            ondelete="CASCADE",
            name="fk_card_evidence_card_profile",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_card_evidence_evidence_profile",
        ),
        sa.CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        sa.CheckConstraint("handle <> ''", name="handle_nonempty"),
    )
    for name, columns in (
        ("ix_card_evidence_profile_id", ["profile_id"]),
        ("ix_card_evidence_card_id", ["card_id"]),
        ("ix_card_evidence_evidence_id", ["evidence_id"]),
    ):
        op.create_index(name, "card_evidence", columns)
    op.create_index(
        "uq_card_evidence_card_ordinal",
        "card_evidence",
        ["card_id", "ordinal"],
        unique=True,
    )
    op.create_index(
        "uq_card_evidence_card_evidence",
        "card_evidence",
        ["card_id", "evidence_id"],
        unique=True,
    )
    op.create_index(
        "uq_card_evidence_card_handle",
        "card_evidence",
        ["card_id", "handle"],
        unique=True,
    )

    op.create_table(
        "operation_ledger",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("client_operation_id", sa.String(length=120), nullable=False),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "request_mac_version",
            sa.String(length=20),
            nullable=False,
            server_default="v1",
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="completed"),
        sa.Column("result_kind", sa.String(length=30), nullable=False),
        sa.Column("result_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_operation_ledger_profile_id",
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'failed')",
            name="status_allowed",
        ),
        sa.CheckConstraint(
            "result_kind IN ('evidence', 'note', 'card', 'chat_message')",
            name="result_kind_allowed",
        ),
    )
    op.create_index("ix_operation_ledger_profile_id", "operation_ledger", ["profile_id"])
    op.create_index(
        "ix_operation_ledger_profile_created",
        "operation_ledger",
        ["profile_id", "created_at"],
    )
    op.create_index(
        "uq_operation_ledger_profile_action_op",
        "operation_ledger",
        ["profile_id", "action", "client_operation_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("operation_ledger")
    op.drop_table("card_evidence")
    op.drop_table("note_evidence")
    op.drop_table("chat_message_evidence")
    op.drop_table("study_evidence")
    with op.batch_alter_table("chat_messages", recreate=_recreate_mode()) as batch:
        batch.drop_index("ix_chat_messages_profile_id")
        batch.drop_constraint("fk_chat_messages_session_profile", type_="foreignkey")
        batch.drop_constraint("uq_chat_messages_id_profile", type_="unique")
        batch.drop_constraint("fk_chat_messages_profile_id", type_="foreignkey")
        batch.drop_column("profile_id")
    with op.batch_alter_table("chat_sessions", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("uq_chat_sessions_id_profile", type_="unique")
    with op.batch_alter_table("exercises", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("uq_exercises_id_profile", type_="unique")
    with op.batch_alter_table("notes", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("uq_notes_id_profile", type_="unique")
