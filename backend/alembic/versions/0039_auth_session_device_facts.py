"""Add session device facts to `auth_sessions` (plan 86d.1).

The family auth kit now captures `ip` and `user_agent` at issuance and writes
a throttled `last_seen_at` on verification; both are personal data cleared on
revoke (session lifetime only). All three columns are nullable because rows
that predate this revision have no value. SQLite gets the portable batch-table
treatment.

Revision ID: 0039_auth_session_device_facts
Revises: 0038_user_profile_avatar
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0039_auth_session_device_facts"
down_revision: str | None = "0038_user_profile_avatar"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    with op.batch_alter_table("auth_sessions", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("ip", sa.String(length=45), nullable=True))
        batch.add_column(sa.Column("user_agent", sa.String(length=512), nullable=True))
        batch.add_column(sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("auth_sessions", recreate=_recreate_mode()) as batch:
        batch.drop_column("last_seen_at")
        batch.drop_column("user_agent")
        batch.drop_column("ip")
