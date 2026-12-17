"""Turn metadata on chat messages and job id on the operation ledger (plan 115 S1 W2).

Revision ID: 0048_turn_metadata_and_ledger
Revises: 0047_study_evidence
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0048_turn_metadata_and_ledger"
down_revision: str | None = "0047_study_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    with op.batch_alter_table("chat_messages", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("turn_mode", sa.String(length=20), nullable=True))
        batch.add_column(sa.Column("intent", sa.String(length=20), nullable=True))
        batch.add_column(sa.Column("approved_provider_digest", sa.String(length=64), nullable=True))
        batch.create_check_constraint(
            "turn_mode_allowed",
            "turn_mode IS NULL OR turn_mode IN ('continue', 'fresh')",
        )
        batch.create_check_constraint(
            "intent_allowed",
            "intent IS NULL OR intent IN ('ask', 'explain', 'quiz', 'theory')",
        )
    with op.batch_alter_table("operation_ledger", recreate=_recreate_mode()) as batch:
        batch.add_column(sa.Column("result_job_id", sa.Uuid(as_uuid=False), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("operation_ledger", recreate=_recreate_mode()) as batch:
        batch.drop_column("result_job_id")
    with op.batch_alter_table("chat_messages", recreate=_recreate_mode()) as batch:
        batch.drop_constraint("intent_allowed", type_="check")
        batch.drop_constraint("turn_mode_allowed", type_="check")
        batch.drop_column("approved_provider_digest")
        batch.drop_column("intent")
        batch.drop_column("turn_mode")
