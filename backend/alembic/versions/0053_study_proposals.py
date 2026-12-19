"""External-harness Study proposals and typed evidence links.

Plan 243 H1A: dedicated Class-B proposal storage (no reuse of chat-only
``chat_proposals``), closed kind/status/created-via/result/stale vocabularies,
binding-scoped idempotency key ``(binding_id, client_operation_id)``, 7-day
expiry and a profile-scoped evidence link table with retention snapshots so
approval can detect removed evidence or changed retention.

Revision ID: 0053_study_proposals
Revises: 0052_mcp_bindings
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0053_study_proposals"
down_revision: str | None = "0052_mcp_bindings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
_PROPOSAL_KINDS = "'note', 'card'"
_PROPOSAL_STATUSES = "'pending', 'approved', 'rejected', 'expired', 'stale'"
_STALE_REASONS = (
    "'ttl_expired', 'binding_revoked', 'binding_expired', 'binding_epoch_changed', "
    "'evidence_missing', 'evidence_retention_changed', 'target_invalid', 'duplicate_card'"
)
_CREATED_VIAS = "'study_ui', 'desktop', 'external_harness'"
_CLIENT_KINDS = "'harness', 'desktop', 'cli', 'other'"
_RESULT_KINDS = "'evidence', 'note', 'card', 'chat_message'"
_RETENTIONS = "'excerpt', 'reference_only', 'redacted'"


def upgrade() -> None:
    op.create_table(
        "study_proposals",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("client_kind", sa.String(length=20), nullable=False),
        sa.Column("created_via", sa.String(length=30), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("client_operation_id", sa.String(length=120), nullable=False),
        sa.Column("request_digest", sa.String(length=64), nullable=False),
        sa.Column("payload", _JSON, nullable=False),
        sa.Column("course_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("node_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("evidence_count", sa.Integer(), nullable=False),
        sa.Column("evidence_digest", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result_kind", sa.String(length=20), nullable=True),
        sa.Column("result_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("stale_reason", sa.String(length=40), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_study_proposals_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["mcp_bindings.id"],
            ondelete="SET NULL",
            name="fk_study_proposals_binding_id",
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["courses.id"],
            ondelete="CASCADE",
            name="fk_study_proposals_course_id",
        ),
        sa.UniqueConstraint("id", "profile_id", name="uq_study_proposals_id_profile"),
        sa.CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        sa.CheckConstraint("client_operation_id <> ''", name="client_operation_id_nonempty"),
        sa.CheckConstraint("request_digest <> ''", name="request_digest_nonempty"),
        sa.CheckConstraint("evidence_digest <> ''", name="evidence_digest_nonempty"),
        sa.CheckConstraint(
            "evidence_count >= 1 AND evidence_count <= 10",
            name="evidence_count_bounded",
        ),
        sa.CheckConstraint(f"created_via IN ({_CREATED_VIAS})", name="created_via_allowed"),
        sa.CheckConstraint(f"kind IN ({_PROPOSAL_KINDS})", name="kind_allowed"),
        sa.CheckConstraint(f"status IN ({_PROPOSAL_STATUSES})", name="status_allowed"),
        sa.CheckConstraint(f"client_kind IN ({_CLIENT_KINDS})", name="client_kind_allowed"),
        sa.CheckConstraint(
            f"result_kind IS NULL OR result_kind IN ({_RESULT_KINDS})",
            name="result_kind_allowed",
        ),
        sa.CheckConstraint(
            f"stale_reason IS NULL OR stale_reason IN ({_STALE_REASONS})",
            name="stale_reason_allowed",
        ),
    )
    for name, columns, unique in (
        (
            "uq_study_proposals_binding_operation",
            ["binding_id", "client_operation_id"],
            True,
        ),
        ("ix_study_proposals_profile_created", ["profile_id", "created_at"], False),
        ("ix_study_proposals_profile_status", ["profile_id", "status"], False),
        ("ix_study_proposals_course", ["course_id"], False),
        ("ix_study_proposals_node", ["node_id"], False),
        ("ix_study_proposals_expires", ["expires_at"], False),
        ("ix_study_proposals_profile_id", ["profile_id"], False),
        ("ix_study_proposals_binding_id", ["binding_id"], False),
    ):
        op.create_index(name, "study_proposals", columns, unique=unique)

    op.create_table(
        "study_proposal_evidence",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("proposal_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("evidence_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("handle", sa.String(length=64), nullable=False),
        sa.Column("retention", sa.String(length=20), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_study_proposal_evidence_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id", "profile_id"],
            ["study_proposals.id", "study_proposals.profile_id"],
            ondelete="CASCADE",
            name="fk_study_proposal_evidence_proposal_profile",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_study_proposal_evidence_evidence_profile",
        ),
        sa.CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        sa.CheckConstraint("handle <> ''", name="handle_nonempty"),
        sa.CheckConstraint(f"retention IN ({_RETENTIONS})", name="retention_allowed"),
    )
    for name, columns, unique in (
        (
            "uq_study_proposal_evidence_proposal_ordinal",
            ["proposal_id", "ordinal"],
            True,
        ),
        (
            "uq_study_proposal_evidence_proposal_evidence",
            ["proposal_id", "evidence_id"],
            True,
        ),
        (
            "uq_study_proposal_evidence_proposal_handle",
            ["proposal_id", "handle"],
            True,
        ),
        ("ix_study_proposal_evidence_profile_id", ["profile_id"], False),
        ("ix_study_proposal_evidence_proposal_id", ["proposal_id"], False),
        ("ix_study_proposal_evidence_evidence_id", ["evidence_id"], False),
    ):
        op.create_index(name, "study_proposal_evidence", columns, unique=unique)


def downgrade() -> None:
    op.drop_table("study_proposal_evidence")
    op.drop_table("study_proposals")
