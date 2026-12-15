"""Uploaded content-addressed persona media assets and thumbnails.

Adds ``ai_persona_media_assets`` keyed by owner + canonical bytes SHA-256 +
kind. Canonical bytes and bounded thumbnails live in the shared blob store;
the two RESTRICT foreign keys keep reference-aware reclamation safe.

Revision ID: 0046_persona_media_assets
Revises: 0045_persona_drafts_and_limits
Create Date: 2026-12-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0046_persona_media_assets"
down_revision: str | None = "0045_persona_drafts_and_limits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_persona_media_assets",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("asset_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("owner_profile_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("blob_sha", sa.String(length=64), nullable=False),
        sa.Column("thumb_blob_sha", sa.String(length=64), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("thumb_width", sa.Integer(), nullable=False),
        sa.Column("thumb_height", sa.Integer(), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_ai_persona_media_assets_owner_user_id",
        ),
        sa.ForeignKeyConstraint(
            ["owner_profile_id"],
            ["profiles.id"],
            ondelete="SET NULL",
            name="fk_ai_persona_media_assets_owner_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["blob_sha"],
            ["blobs.sha256"],
            ondelete="RESTRICT",
            name="fk_ai_persona_media_assets_blob_sha",
        ),
        sa.ForeignKeyConstraint(
            ["thumb_blob_sha"],
            ["blobs.sha256"],
            ondelete="RESTRICT",
            name="fk_ai_persona_media_assets_thumb_blob_sha",
        ),
        sa.UniqueConstraint(
            "owner_user_id",
            "asset_id",
            "kind",
            name="uq_ai_persona_media_assets_owner_asset_kind",
        ),
        sa.CheckConstraint("kind IN ('avatar', 'tag')", name="kind_allowed"),
        sa.CheckConstraint(
            "width > 0 AND height > 0 AND thumb_width > 0 AND thumb_height > 0 AND bytes > 0",
            name="media_dimensions_positive",
        ),
    )
    op.create_index(
        "ix_ai_persona_media_assets_asset_id",
        "ai_persona_media_assets",
        ["asset_id"],
    )
    op.create_index(
        "ix_ai_persona_media_assets_owner_user_id",
        "ai_persona_media_assets",
        ["owner_user_id"],
    )


def downgrade() -> None:
    op.drop_table("ai_persona_media_assets")
