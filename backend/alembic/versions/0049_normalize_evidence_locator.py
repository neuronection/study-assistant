"""Normalize JSON-null evidence locators to SQL NULL (plan 115 S1 W3-OPS).

Pre-upgrade rows could store a JSON ``null`` locator (for example through the
JSON type's default ``none_as_null=False`` binding on raw restore paths).
Retention redaction requires SQL NULL (``redacted_locator_null`` CHECK), so
this data-only revision rewrites those values to SQL NULL without changing
the schema.

Revision ID: 0049_normalize_evidence_locator
Revises: 0048_turn_metadata_and_ledger
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0049_normalize_evidence_locator"
down_revision: str | None = "0048_turn_metadata_and_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "UPDATE study_evidence SET locator = NULL "
                "WHERE locator IS NOT NULL AND jsonb_typeof(locator) = 'null'"
            )
        )
    else:
        bind.execute(
            sa.text(
                "UPDATE study_evidence SET locator = NULL "
                "WHERE locator IS NOT NULL AND json_type(locator) = 'null'"
            )
        )


def downgrade() -> None:
    # Data-only normalization: SQL NULL and JSON null both mean "no locator",
    # so the downgrade intentionally does not rewrite rows back to JSON null.
    pass
