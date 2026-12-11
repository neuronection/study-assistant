"""Add bounded display details to `audit_events` (plan 88b adoption).

The auth kit's transactional admin mutations pass a small, secret-free
`details` payload (e.g. `is_admin` / `is_active`). It is nullable so existing
rows and best-effort auth events stay valid. SQLite gets the portable
batch-table treatment.

Revision ID: 0040_audit_event_details
Revises: 0039_auth_session_device_facts
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0040_audit_event_details"
down_revision: str | None = "0039_auth_session_device_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    with op.batch_alter_table("audit_events", recreate=_recreate_mode()) as batch:
        batch.add_column(
            sa.Column(
                "details",
                sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("audit_events", recreate=_recreate_mode()) as batch:
        batch.drop_column("details")
