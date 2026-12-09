"""Add the account-level user profile and its ordered links (plan 85).

`user_profiles` is one row per `users` row (PK/FK, CASCADE); `details` is a
portable JSON column (JSONB on PostgreSQL) whose product version is embedded
in the object. `user_profile_links` is the typed child table. Existing users
are backfilled with a bound UTC timestamp.

Revision ID: 0037_user_profiles
Revises: 0036_course_language
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "0037_user_profiles"
down_revision: str | None = "0036_course_language"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DETAILS_DEFAULT = '{"schemaVersion": 1, "product": "study"}'


def upgrade() -> None:
    op.create_table(
        "user_profiles",
        sa.Column("user_id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("bio", sa.Text(), nullable=False, server_default=""),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column(
            "details",
            sa.JSON(),
            nullable=False,
            server_default=sa.text(f"'{_DETAILS_DEFAULT}'"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE", name="fk_user_profiles_user_id"
        ),
    )

    op.create_table(
        "user_profile_links",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("user_profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_profile_id"],
            ["user_profiles.user_id"],
            ondelete="CASCADE",
            name="fk_user_profile_links_user_profile_id",
        ),
        sa.CheckConstraint(
            "kind IN ('linkedin', 'github', 'portfolio', 'website', 'other')",
            name="kind_allowed",
        ),
        sa.CheckConstraint(
            "sort_order >= 0",
            name="sort_order_non_negative",
        ),
    )
    op.create_index(
        "ix_user_profile_links_user_profile_id",
        "user_profile_links",
        ["user_profile_id"],
    )

    now = datetime.now(UTC)
    op.execute(
        sa.text(
            """
            INSERT INTO user_profiles
                (user_id, display_name, bio, timezone, details, created_at, updated_at)
            SELECT u.id, NULL, '', NULL, '{"schemaVersion": 1, "product": "study"}',
                   :now, :now
              FROM users u
             WHERE NOT EXISTS (
                   SELECT 1 FROM user_profiles p WHERE p.user_id = u.id
             )
            """
        ).bindparams(now=now)
    )


def downgrade() -> None:
    op.drop_index("ix_user_profile_links_user_profile_id", table_name="user_profile_links")
    op.drop_table("user_profile_links")
    op.drop_table("user_profiles")
