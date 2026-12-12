"""Persona tables, conversation attribution and skill locale metadata (plan 87b).

Additive only: the persona tables, the attribution columns on
`chat_sessions` / `chat_proposals` / `ai_interactions`, and the skill-store
extension (`skill_versions` defaults + `skill_version_locales`). Existing
prompts, skill instructions and rows are never rewritten; the skill columns
carry server defaults so pre-existing rows read exactly as today.

Revision ID: 0041_personas
Revises: 0040_audit_event_details
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0041_personas"
down_revision: str | None = "0040_audit_event_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCOPE_OWNER_CHECK = (
    "(scope = 'system' AND user_id IS NULL AND scope_ref IS NULL) OR "
    "(scope = 'user' AND user_id IS NOT NULL AND scope_ref IS NOT NULL)"
)
_SYSTEM_ROW = "scope = 'system' AND deleted_at IS NULL"
_USER_ROW = "scope = 'user' AND deleted_at IS NULL"


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def _partial_unique(name: str, *columns: str, where: str) -> None:
    op.create_index(
        name,
        "ai_personas",
        list(columns),
        unique=True,
        sqlite_where=sa.text(where),
        postgresql_where=sa.text(where),
    )


def upgrade() -> None:
    op.create_table(
        "ai_personas",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("seed_key", sa.String(length=200), nullable=True),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("scope_ref", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("name_normalized", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("icon", sa.String(length=40), nullable=False, server_default="sparkles"),
        sa.Column("accent", sa.String(length=20), nullable=False, server_default="neutral"),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="published"),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_version_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("forked_from_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("copyable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("updated_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="fk_ai_personas_user_id"
        ),
        sa.ForeignKeyConstraint(
            ["scope_ref"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_ai_personas_scope_ref",
        ),
        sa.ForeignKeyConstraint(
            ["forked_from_id"],
            ["ai_personas.id"],
            ondelete="SET NULL",
            name="fk_ai_personas_forked_from_id",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_ai_personas_created_by",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_ai_personas_updated_by",
        ),
        sa.CheckConstraint("scope IN ('system', 'user')", name="scope_allowed"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="status_allowed"),
        sa.CheckConstraint(_SCOPE_OWNER_CHECK, name="scope_owner_consistent"),
        sa.CheckConstraint("key <> '' AND name_normalized <> ''", name="key_nonempty"),
    )
    _partial_unique("uq_ai_personas_system_key", "key", where=_SYSTEM_ROW)
    _partial_unique("uq_ai_personas_system_name", "name_normalized", where=_SYSTEM_ROW)
    _partial_unique("uq_ai_personas_user_key", "user_id", "scope_ref", "key", where=_USER_ROW)
    _partial_unique(
        "uq_ai_personas_user_name",
        "user_id",
        "scope_ref",
        "name_normalized",
        where=_USER_ROW,
    )
    op.create_index(
        "uq_ai_personas_seed_key",
        "ai_personas",
        ["seed_key"],
        unique=True,
        sqlite_where=sa.text("seed_key IS NOT NULL"),
        postgresql_where=sa.text("seed_key IS NOT NULL"),
    )
    op.create_index(
        "ix_ai_personas_user_status",
        "ai_personas",
        ["user_id", "scope_ref", "status"],
    )
    op.create_index("ix_ai_personas_scope_status", "ai_personas", ["scope", "status"])

    op.create_table(
        "ai_persona_versions",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("persona_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("default_locale", sa.String(length=20), nullable=False, server_default="en"),
        sa.Column("prompt_template", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "template_engine",
            sa.String(length=20),
            nullable=False,
            server_default="restricted",
        ),
        sa.Column(
            "variables_schema",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("response_language", sa.String(length=20), nullable=False, server_default="auto"),
        sa.Column("language_notes", sa.String(length=500), nullable=False, server_default=""),
        sa.Column(
            "generation_config",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["persona_id"],
            ["ai_personas.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_versions_persona_id",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_versions_created_by",
        ),
        sa.UniqueConstraint("persona_id", "version", name="uq_ai_persona_versions_persona_version"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.CheckConstraint(
            "template_engine IN ('restricted', 'jinja_sandboxed')",
            name="template_engine_allowed",
        ),
        sa.CheckConstraint(
            "response_language = 'auto' OR length(response_language) BETWEEN 2 AND 20",
            name="response_language_valid",
        ),
    )

    op.create_table(
        "ai_persona_locales",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("version_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("locale", sa.String(length=20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("language_notes", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("prompt_template", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="published"),
        sa.Column("source", sa.String(length=10), nullable=False, server_default="authored"),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["ai_persona_versions.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_locales_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_locales_reviewed_by",
        ),
        sa.UniqueConstraint(
            "version_id",
            "locale",
            "revision",
            name="uq_ai_persona_locales_version_locale_revision",
        ),
        sa.CheckConstraint("revision >= 1", name="revision_positive"),
        sa.CheckConstraint("status IN ('draft', 'published', 'superseded')", name="status_allowed"),
        sa.CheckConstraint("source IN ('authored', 'machine')", name="source_allowed"),
    )
    op.create_index(
        "ix_ai_persona_locales_version_locale",
        "ai_persona_locales",
        ["version_id", "locale"],
    )

    op.create_table(
        "ai_persona_tool_rules",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("version_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("tool_key", sa.String(length=200), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=False, server_default="inherit"),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["ai_persona_versions.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_tool_rules_version_id",
        ),
        sa.UniqueConstraint("version_id", "tool_key", name="uq_ai_persona_tool_rules_version_tool"),
        sa.CheckConstraint("mode IN ('inherit', 'allow', 'deny')", name="mode_allowed"),
    )

    op.create_table(
        "ai_persona_skill_defaults",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("version_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("skill_key", sa.String(length=80), nullable=False),
        sa.Column("skill_version_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("activation", sa.String(length=10), nullable=False, server_default="off"),
        sa.Column("variables", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["ai_persona_versions.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_skill_defaults_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["skill_version_id"],
            ["skill_versions.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_skill_defaults_skill_version_id",
        ),
        sa.UniqueConstraint(
            "version_id", "skill_key", name="uq_ai_persona_skill_defaults_version_skill"
        ),
        sa.CheckConstraint(
            "activation IN ('always', 'available', 'manual', 'off')",
            name="activation_allowed",
        ),
    )
    op.create_index(
        "ix_ai_persona_skill_defaults_version_priority",
        "ai_persona_skill_defaults",
        ["version_id", "priority"],
    )

    op.create_table(
        "ai_persona_defaults",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("scope", sa.String(length=10), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("scope_ref", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("persona_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("locked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="fk_ai_persona_defaults_user_id"
        ),
        sa.ForeignKeyConstraint(
            ["scope_ref"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_defaults_scope_ref",
        ),
        sa.ForeignKeyConstraint(
            ["persona_id"],
            ["ai_personas.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_defaults_persona_id",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_defaults_created_by",
        ),
        sa.CheckConstraint("scope IN ('system', 'user')", name="scope_allowed"),
        sa.CheckConstraint(_SCOPE_OWNER_CHECK, name="scope_owner_consistent"),
    )
    op.create_index(
        "uq_ai_persona_defaults_user",
        "ai_persona_defaults",
        ["user_id", "scope_ref"],
        unique=True,
        sqlite_where=sa.text("scope = 'user'"),
        postgresql_where=sa.text("scope = 'user'"),
    )
    op.create_index(
        "uq_ai_persona_defaults_system",
        "ai_persona_defaults",
        ["scope"],
        unique=True,
        sqlite_where=sa.text("scope = 'system'"),
        postgresql_where=sa.text("scope = 'system'"),
    )

    op.create_table(
        "skill_version_locales",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("version_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("locale", sa.String(length=20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=160), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="published"),
        sa.Column("source", sa.String(length=10), nullable=False, server_default="authored"),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["skill_versions.id"],
            ondelete="CASCADE",
            name="fk_skill_version_locales_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_skill_version_locales_reviewed_by",
        ),
        sa.UniqueConstraint(
            "version_id",
            "locale",
            "revision",
            name="uq_skill_version_locales_version_locale_revision",
        ),
        sa.CheckConstraint("revision >= 1", name="revision_positive"),
        sa.CheckConstraint("status IN ('draft', 'published', 'superseded')", name="status_allowed"),
        sa.CheckConstraint("source IN ('authored', 'machine')", name="source_allowed"),
    )
    op.create_index(
        "ix_skill_version_locales_version_locale",
        "skill_version_locales",
        ["version_id", "locale"],
    )

    with op.batch_alter_table("chat_sessions", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("persona_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.add_column(sa.Column("persona_locale", sa.String(length=20), nullable=True))
        batch.create_foreign_key(
            "fk_chat_sessions_persona_id",
            "ai_personas",
            ["persona_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index("ix_chat_sessions_persona_id", "chat_sessions", ["persona_id"])

    with op.batch_alter_table("chat_proposals", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("persona_version_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.add_column(sa.Column("persona_locale", sa.String(length=20), nullable=True))
        batch.add_column(sa.Column("persona_locale_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.add_column(sa.Column("variable_snapshot", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("bound_tool_keys", sa.JSON(), nullable=True))
        batch.create_foreign_key(
            "fk_chat_proposals_persona_version_id",
            "ai_persona_versions",
            ["persona_version_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_chat_proposals_persona_locale_id",
            "ai_persona_locales",
            ["persona_locale_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("ai_interactions", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("persona_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.add_column(sa.Column("persona_version_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.add_column(sa.Column("persona_locale", sa.String(length=20), nullable=True))
        batch.add_column(sa.Column("persona_locale_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.add_column(sa.Column("prompt_hash", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("skill_version_ids", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("bound_tool_keys", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("tool_policy_hash", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("fallback_from", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("fallback_to", sa.String(length=40), nullable=True))

    with op.batch_alter_table("skill_versions", recreate=_recreate_mode()) as batch:
        batch.add_column(
            sa.Column("default_locale", sa.String(length=20), nullable=False, server_default="en")
        )
        batch.add_column(
            sa.Column("activation", sa.String(length=10), nullable=False, server_default="off")
        )
        batch.add_column(
            sa.Column("tool_keys", sa.JSON(), nullable=False, server_default=sa.text("'[]'"))
        )
        batch.add_column(
            sa.Column(
                "variables_schema",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )
        batch.add_column(
            sa.Column(
                "risk_class", sa.String(length=20), nullable=False, server_default="read-only"
            )
        )
        batch.add_column(sa.Column("priority", sa.Integer(), nullable=False, server_default="0"))
    with op.batch_alter_table("skill_versions", recreate=_recreate_mode()) as batch:
        batch.create_check_constraint(
            "activation_allowed",
            "activation IN ('always', 'available', 'manual', 'off')",
        )


def downgrade() -> None:
    with op.batch_alter_table("skill_versions", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("activation_allowed", type_="check")
        batch.drop_column("priority")
        batch.drop_column("risk_class")
        batch.drop_column("variables_schema")
        batch.drop_column("tool_keys")
        batch.drop_column("activation")
        batch.drop_column("default_locale")

    with op.batch_alter_table("ai_interactions", recreate=_recreate_mode()) as batch:
        batch.drop_column("fallback_to")
        batch.drop_column("fallback_from")
        batch.drop_column("tool_policy_hash")
        batch.drop_column("bound_tool_keys")
        batch.drop_column("skill_version_ids")
        batch.drop_column("prompt_hash")
        batch.drop_column("persona_locale_id")
        batch.drop_column("persona_locale")
        batch.drop_column("persona_version_id")
        batch.drop_column("persona_id")

    with op.batch_alter_table("chat_proposals", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("fk_chat_proposals_persona_locale_id", type_="foreignkey")
        batch.drop_constraint("fk_chat_proposals_persona_version_id", type_="foreignkey")
        batch.drop_column("bound_tool_keys")
        batch.drop_column("variable_snapshot")
        batch.drop_column("persona_locale_id")
        batch.drop_column("persona_locale")
        batch.drop_column("persona_version_id")

    op.drop_index("ix_chat_sessions_persona_id", table_name="chat_sessions")
    with op.batch_alter_table("chat_sessions", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("fk_chat_sessions_persona_id", type_="foreignkey")
        batch.drop_column("persona_locale")
        batch.drop_column("persona_id")

    op.drop_index(
        "ix_skill_version_locales_version_locale",
        table_name="skill_version_locales",
    )
    op.drop_table("skill_version_locales")

    op.drop_index(
        "ix_ai_persona_skill_defaults_version_priority",
        table_name="ai_persona_skill_defaults",
    )
    op.drop_table("ai_persona_defaults")
    op.drop_table("ai_persona_skill_defaults")
    op.drop_table("ai_persona_tool_rules")
    op.drop_index("ix_ai_persona_locales_version_locale", table_name="ai_persona_locales")
    op.drop_table("ai_persona_locales")
    op.drop_table("ai_persona_versions")

    op.drop_index("ix_ai_personas_scope_status", table_name="ai_personas")
    op.drop_index("ix_ai_personas_user_status", table_name="ai_personas")
    op.drop_index("uq_ai_personas_seed_key", table_name="ai_personas")
    op.drop_index("uq_ai_personas_user_name", table_name="ai_personas")
    op.drop_index("uq_ai_personas_user_key", table_name="ai_personas")
    op.drop_index("uq_ai_personas_system_name", table_name="ai_personas")
    op.drop_index("uq_ai_personas_system_key", table_name="ai_personas")
    op.drop_table("ai_personas")
