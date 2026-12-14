"""Optional persona avatar image data URL and authored tags.

Adds ``avatar`` (nullable JSON: ``{data_url}``) and ``tags`` (JSON list,
default ``[]``) to ``ai_personas``. Both are boundary-validated by the persona
service (image magic bytes and decoded byte caps); built-in personas keep
``avatar = NULL`` and ``tags = []``.

Revision ID: 0044_persona_media_tags
Revises: 0043_auth_step_up_proofs
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0044_persona_media_tags"
down_revision: str | None = "0043_auth_step_up_proofs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("ai_personas", sa.Column("avatar", _JSON, nullable=True))
    op.add_column(
        "ai_personas",
        sa.Column("tags", _JSON, nullable=False, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("ai_personas", "tags")
    op.drop_column("ai_personas", "avatar")
