"""MCP client bindings, grants, epochs, replay, revocations and redacted audit.

Plan 258 T3.1 / ADR-0088. Product-owned schema for local Study stdio MCP
bindings: pairing codes and opaque tokens are SHA-256 hex digests at rest;
bindings/grants carry server-derived user/profile scoping, closed scopes and
course/node allowlist bounds; epochs and revocations support the restore
marker bump; replay claims are unique on ``(binding_id, jti)``; audit rows are
redacted ids/refs/enums/hashes only.

Revision ID: 0052_mcp_bindings
Revises: 0051_source_revisions
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0052_mcp_bindings"
down_revision: str | None = "0051_source_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
_CLIENT_KINDS = "'harness', 'desktop', 'cli', 'other'"
_SCOPES = "'study.read', 'study.stage', 'study.propose'"
_AUDIT_VIAS = "'stdio', 'http', 'management', 'exchange'"
_AUDIT_OUTCOMES = "'ok', 'denied', 'error'"
_REVOCATION_KINDS = "'binding', 'token', 'epoch', 'family', 'receipt', 'payload', 'replay'"


def upgrade() -> None:
    op.create_table(
        "mcp_bindings",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("client_kind", sa.String(length=20), nullable=False),
        sa.Column("client_label", sa.String(length=200), nullable=True),
        sa.Column("client_key_thumbprint", sa.String(length=128), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("scopes", _JSON, nullable=False),
        sa.Column("allowed_course_ids", _JSON, nullable=True),
        sa.Column("allowed_node_ids", _JSON, nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("legacy_local_only", sa.Boolean(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="fk_mcp_bindings_user_id"
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_mcp_bindings_profile_id",
        ),
        sa.CheckConstraint("token_hash <> ''", name="token_hash_nonempty"),
        sa.CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        sa.CheckConstraint(f"client_kind IN ({_CLIENT_KINDS})", name="client_kind_allowed"),
    )
    for name, columns, unique in (
        ("uq_mcp_bindings_token_hash", ["token_hash"], True),
        ("ix_mcp_bindings_user_profile", ["user_id", "profile_id"], False),
        ("ix_mcp_bindings_profile", ["profile_id"], False),
    ):
        op.create_index(name, "mcp_bindings", columns, unique=unique)

    op.create_table(
        "mcp_grants",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("scope", sa.String(length=40), nullable=False),
        sa.Column("allowed_course_ids", _JSON, nullable=True),
        sa.Column("allowed_node_ids", _JSON, nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["mcp_bindings.id"],
            ondelete="CASCADE",
            name="fk_mcp_grants_binding_id",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_mcp_grants_profile_id",
        ),
        sa.CheckConstraint("scope <> ''", name="scope_nonempty"),
        sa.CheckConstraint(f"scope IN ({_SCOPES})", name="scope_allowed"),
    )
    for name, columns, unique in (
        ("uq_mcp_grants_binding_scope", ["binding_id", "scope"], True),
        ("ix_mcp_grants_profile", ["profile_id"], False),
    ):
        op.create_index(name, "mcp_grants", columns, unique=unique)

    op.create_table(
        "mcp_pairing_codes",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("client_kind", sa.String(length=20), nullable=False),
        sa.Column("client_label", sa.String(length=200), nullable=True),
        sa.Column("scopes", _JSON, nullable=False),
        sa.Column("allowed_course_ids", _JSON, nullable=True),
        sa.Column("allowed_node_ids", _JSON, nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_mcp_pairing_codes_user_id",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_mcp_pairing_codes_profile_id",
        ),
        sa.CheckConstraint("code_hash <> ''", name="code_hash_nonempty"),
        sa.CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        sa.CheckConstraint(f"client_kind IN ({_CLIENT_KINDS})", name="client_kind_allowed"),
    )
    for name, columns, unique in (
        ("uq_mcp_pairing_codes_code_hash", ["code_hash"], True),
        ("ix_mcp_pairing_codes_user", ["user_id"], False),
        ("ix_mcp_pairing_codes_profile", ["profile_id"], False),
        ("ix_mcp_pairing_codes_expires", ["expires_at"], False),
    ):
        op.create_index(name, "mcp_pairing_codes", columns, unique=unique)

    op.create_table(
        "mcp_epochs",
        sa.Column("key", sa.String(length=32), primary_key=True),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("restore_marker", sa.String(length=128), nullable=False),
        sa.Column("last_reason", sa.String(length=100), nullable=True),
        sa.Column("initialized_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("key = 'current'", name="key_current"),
        sa.CheckConstraint("epoch >= 1", name="epoch_positive"),
        sa.CheckConstraint("restore_marker <> ''", name="restore_marker_nonempty"),
    )

    op.create_table(
        "mcp_replay",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("jti", sa.String(length=128), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["mcp_bindings.id"],
            ondelete="CASCADE",
            name="fk_mcp_replay_binding_id",
        ),
        sa.CheckConstraint("jti <> ''", name="jti_nonempty"),
    )
    for name, columns, unique in (
        ("uq_mcp_replay_binding_jti", ["binding_id", "jti"], True),
        ("ix_mcp_replay_expires", ["expires_at"], False),
    ):
        op.create_index(name, "mcp_replay", columns, unique=unique)

    op.create_table(
        "mcp_receipts",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("receipt_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["mcp_bindings.id"],
            ondelete="CASCADE",
            name="fk_mcp_receipts_binding_id",
        ),
        sa.CheckConstraint("receipt_hash <> ''", name="receipt_hash_nonempty"),
    )
    op.create_index("ix_mcp_receipts_binding", "mcp_receipts", ["binding_id"])

    op.create_table(
        "mcp_payloads",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["mcp_bindings.id"],
            ondelete="CASCADE",
            name="fk_mcp_payloads_binding_id",
        ),
        sa.CheckConstraint("payload_hash <> ''", name="payload_hash_nonempty"),
    )
    op.create_index("ix_mcp_payloads_binding", "mcp_payloads", ["binding_id"])

    op.create_table(
        "mcp_revocations",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("identifier", sa.String(length=200), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=100), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("identifier <> ''", name="identifier_nonempty"),
        sa.CheckConstraint(f"kind IN ({_REVOCATION_KINDS})", name="kind_allowed"),
    )
    for name, columns in (
        ("ix_mcp_revocations_kind_identifier", ["kind", "identifier"]),
        ("ix_mcp_revocations_epoch", ["epoch"]),
    ):
        op.create_index(name, "mcp_revocations", columns)

    op.create_table(
        "mcp_audit",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("created_via", sa.String(length=20), nullable=False),
        sa.Column("tool", sa.String(length=80), nullable=False),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("details", _JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["binding_id"],
            ["mcp_bindings.id"],
            ondelete="SET NULL",
            name="fk_mcp_audit_binding_id",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="SET NULL", name="fk_mcp_audit_user_id"
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="SET NULL",
            name="fk_mcp_audit_profile_id",
        ),
        sa.CheckConstraint("tool <> ''", name="tool_nonempty"),
        sa.CheckConstraint(f"created_via IN ({_AUDIT_VIAS})", name="created_via_allowed"),
        sa.CheckConstraint(f"outcome IN ({_AUDIT_OUTCOMES})", name="outcome_allowed"),
    )
    for name, columns in (
        ("ix_mcp_audit_binding_created", ["binding_id", "created_at"]),
        ("ix_mcp_audit_user_created", ["user_id", "created_at"]),
    ):
        op.create_index(name, "mcp_audit", columns)


def downgrade() -> None:
    for table in (
        "mcp_audit",
        "mcp_revocations",
        "mcp_payloads",
        "mcp_receipts",
        "mcp_replay",
        "mcp_epochs",
        "mcp_pairing_codes",
        "mcp_grants",
        "mcp_bindings",
    ):
        op.drop_table(table)
