"""Per-persona drafts and contract-limit alignment (plan 244 §B / 246 §1).

Adds ``ai_persona_drafts`` (one staged identity/media/working-version row per
persona, cascading with the persona) and normalizes/aligns the published
persona/locale columns to the canonical persona contract limits:
name 40, description 120, language notes 500, locale code 35, locale
name/description 40/120.

Normalization policy for pre-existing rows (documented in
``docs/dev/schema-contract.md``): over-long names/descriptions are truncated
to the contract ceiling; a truncated system/user name that would collide in
its scope gets a deterministic `` 2``/`` 3`` suffix within the 40-character
budget; an unknown legacy icon/accent resets to ``sparkles``/``neutral``;
over-long locale metadata is truncated. No persona row is deleted.

Revision ID: 0045_persona_drafts_and_limits
Revises: 0044_persona_media_tags
Create Date: 2026-12-15
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0045_persona_drafts_and_limits"
down_revision: str | None = "0044_persona_media_tags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

_PERSONA_NAME_MAX = 40
_PERSONA_DESCRIPTION_MAX = 120
_LOCALE_NAME_MAX = 40
_LOCALE_DESCRIPTION_MAX = 120
_LOCALE_CODE_MAX = 35
_ICONS = frozenset(
    {
        "sparkles",
        "compass",
        "briefcase",
        "graduation-cap",
        "heart-pulse",
        "search",
        "focus",
        "book-open",
        "message-circle",
        "wand",
    }
)
_ACCENTS = frozenset({"primary", "ai", "success", "warning", "neutral"})


def _normalize_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).strip().casefold().split())


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def _truncate(value: str | None, limit: int) -> str:
    return (value or "")[:limit]


def _normalize_legacy_rows(bind: sa.Connection) -> None:
    rows = list(
        bind.execute(
            sa.text(
                "SELECT id, scope, user_id, scope_ref, name, description, icon, accent, "
                "deleted_at FROM ai_personas ORDER BY created_at, id"
            )
        ).mappings()
    )
    used: dict[tuple[str, str | None, str | None], set[str]] = {}
    for row in rows:
        raw_name = str(row["name"] or "").strip() or "persona"
        name = raw_name[:_PERSONA_NAME_MAX].strip() or "persona"
        key_scope = (
            str(row["scope"]),
            str(row["user_id"]) if row["user_id"] is not None else None,
            str(row["scope_ref"]) if row["scope_ref"] is not None else None,
        )
        bucket = used.setdefault(key_scope, set())
        candidate = name
        counter = 2
        while _normalize_name(candidate) in bucket:
            suffix = f" {counter}"
            candidate = f"{name[: _PERSONA_NAME_MAX - len(suffix)]}{suffix}"
            counter += 1
        bucket.add(_normalize_name(candidate))
        description = _truncate(row["description"], _PERSONA_DESCRIPTION_MAX)
        icon = row["icon"] if row["icon"] in _ICONS else "sparkles"
        accent = row["accent"] if row["accent"] in _ACCENTS else "neutral"
        bind.execute(
            sa.text(
                "UPDATE ai_personas SET name = :name, name_normalized = :normalized, "
                "description = :description, icon = :icon, accent = :accent "
                "WHERE id = :id"
            ),
            {
                "id": row["id"],
                "name": candidate,
                "normalized": _normalize_name(candidate),
                "description": description,
                "icon": icon,
                "accent": accent,
            },
        )

    bind.execute(
        sa.text(
            "UPDATE ai_persona_versions SET "
            "default_locale = substr(default_locale, 1, :code_max), "
            "response_language = CASE WHEN response_language = 'auto' THEN 'auto' "
            "ELSE substr(response_language, 1, :code_max) END, "
            "language_notes = substr(language_notes, 1, 500)"
        ),
        {"code_max": _LOCALE_CODE_MAX},
    )
    bind.execute(
        sa.text(
            "UPDATE ai_persona_locales SET "
            "locale = substr(locale, 1, :code_max), "
            "name = substr(name, 1, :name_max), "
            "description = substr(description, 1, :description_max)"
        ),
        {
            "code_max": _LOCALE_CODE_MAX,
            "name_max": _LOCALE_NAME_MAX,
            "description_max": _LOCALE_DESCRIPTION_MAX,
        },
    )


def upgrade() -> None:
    bind = op.get_bind()
    _normalize_legacy_rows(bind)

    op.create_table(
        "ai_persona_drafts",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("persona_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("name_normalized", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("icon", sa.String(length=40), nullable=False, server_default="sparkles"),
        sa.Column("accent", sa.String(length=20), nullable=False, server_default="neutral"),
        sa.Column("avatar", _JSON, nullable=True),
        sa.Column("tags", _JSON, nullable=False, server_default=sa.text("'[]'")),
        sa.Column("copyable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("version_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("updated_by", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["persona_id"],
            ["ai_personas.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_drafts_persona_id",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["ai_persona_versions.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_drafts_version_id",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_drafts_updated_by",
        ),
        sa.UniqueConstraint("persona_id", name="uq_ai_persona_drafts_persona_id"),
        sa.CheckConstraint("revision >= 1", name="revision_positive"),
    )

    with op.batch_alter_table("ai_personas", recreate=_recreate_mode()) as batch:
        batch.alter_column("name", existing_type=sa.String(length=80), type_=sa.String(length=40))
        batch.alter_column(
            "description", existing_type=sa.String(length=160), type_=sa.String(length=120)
        )
    with op.batch_alter_table("ai_persona_versions", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("response_language_valid", type_="check")
        batch.alter_column(
            "default_locale", existing_type=sa.String(length=20), type_=sa.String(length=35)
        )
        batch.alter_column(
            "response_language", existing_type=sa.String(length=20), type_=sa.String(length=35)
        )
        batch.create_check_constraint(
            "response_language_valid",
            "response_language = 'auto' OR length(response_language) BETWEEN 2 AND 35",
        )
    with op.batch_alter_table("ai_persona_locales", recreate=_recreate_mode()) as batch:
        batch.alter_column("locale", existing_type=sa.String(length=20), type_=sa.String(length=35))
        batch.alter_column("name", existing_type=sa.String(length=80), type_=sa.String(length=40))
        batch.alter_column(
            "description", existing_type=sa.String(length=160), type_=sa.String(length=120)
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE ai_persona_versions SET "
            "response_language = CASE WHEN response_language = 'auto' THEN 'auto' "
            "ELSE substr(response_language, 1, 20) END, "
            "default_locale = substr(default_locale, 1, 20)"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE ai_persona_locales SET locale = substr(locale, 1, 20), "
            "name = substr(name, 1, 80), description = substr(description, 1, 160)"
        )
    )
    bind.execute(sa.text("UPDATE ai_personas SET description = substr(description, 1, 160)"))
    with op.batch_alter_table("ai_persona_locales", recreate=_recreate_mode()) as batch:
        batch.alter_column(
            "description", existing_type=sa.String(length=120), type_=sa.String(length=160)
        )
        batch.alter_column("name", existing_type=sa.String(length=40), type_=sa.String(length=80))
        batch.alter_column("locale", existing_type=sa.String(length=35), type_=sa.String(length=20))
    with op.batch_alter_table("ai_persona_versions", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("response_language_valid", type_="check")
        batch.alter_column(
            "response_language", existing_type=sa.String(length=35), type_=sa.String(length=20)
        )
        batch.alter_column(
            "default_locale", existing_type=sa.String(length=35), type_=sa.String(length=20)
        )
        batch.create_check_constraint(
            "response_language_valid",
            "response_language = 'auto' OR length(response_language) BETWEEN 2 AND 20",
        )
    with op.batch_alter_table("ai_personas", recreate=_recreate_mode()) as batch:
        batch.alter_column(
            "description", existing_type=sa.String(length=120), type_=sa.String(length=160)
        )
        batch.alter_column("name", existing_type=sa.String(length=40), type_=sa.String(length=80))
    op.drop_table("ai_persona_drafts")
