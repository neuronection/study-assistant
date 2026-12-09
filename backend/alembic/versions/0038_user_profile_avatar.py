"""Add the account avatar reference to `user_profiles` (plan 86 Phase 1).

`avatar_sha` is a nullable content-addressed reference into the shared
`blobs.sha256` store (``RESTRICT`` so a referenced blob cannot be deleted
underneath a live profile); `avatar_updated_at` records the last avatar
change. SQLite gets the portable batch-table treatment.

Revision ID: 0038_user_profile_avatar
Revises: 0037_user_profiles
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0038_user_profile_avatar"
down_revision: str | None = "0037_user_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_NAME = "fk_user_profiles_avatar_sha"


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    with op.batch_alter_table("user_profiles", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("avatar_sha", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column("avatar_updated_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.create_foreign_key(
            _FK_NAME,
            "blobs",
            ["avatar_sha"],
            ["sha256"],
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_profiles", recreate=_recreate_mode()) as batch:
        # SQLite's batch recreate cannot drop a column that participates in a
        # foreign key; drop the constraint before the column.
        batch.drop_constraint(_FK_NAME, type_="foreignkey")
        batch.drop_column("avatar_sha")
        batch.drop_column("avatar_updated_at")
