"""Operation ledger active-store expiry window (plan 116 S1 hardening H1-A).

Adds ``operation_ledger.expires_at`` NOT NULL with no server default, backfills
pre-existing rows from ``created_at + 7 days`` (the frozen historical retention
default), then creates the deterministic purge index. The column is added
nullable first so the backfill needs no temporary server default on either
dialect; NOT NULL lands only after every row has a value.

Revision ID: 0050_operation_ledger_expires_at
Revises: 0049_normalize_evidence_locator
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0050_operation_ledger_expires_at"
down_revision: str | None = "0049_normalize_evidence_locator"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LEGACY_LEDGER_RETENTION_DAYS = 7
_BACKFILL_BATCH_SIZE = 500


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def _parse_created_at(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        created = raw
    elif isinstance(raw, str):
        created = datetime.fromisoformat(raw)
    else:
        raise ValueError("operation_ledger.created_at is not a timestamp")
    if created.tzinfo is None:
        return created.replace(tzinfo=UTC)
    return created.astimezone(UTC)


def upgrade() -> None:
    bind = op.get_bind()
    recreate = _recreate_mode()
    # 1. Nullable column first (no temporary server default is introduced).
    with op.batch_alter_table("operation_ledger", recreate=recreate) as batch:
        batch.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))

    # 2. Backfill every existing row from created_at + 7 days in typed bind
    # batches keyed by id using keyset-paginated reads (no full-table load);
    # parse ISO text/timezone-normalize in Python so SQLite and PostgreSQL
    # share one exact rule.
    ledger = sa.table(
        "operation_ledger",
        sa.column("id", sa.Uuid(as_uuid=False)),
        sa.column("created_at", sa.String),
        sa.column("expires_at", sa.DateTime(timezone=True)),
    )
    last_id: str | None = None
    while True:
        select_statement = (
            sa.select(ledger.c.id, ledger.c.created_at)
            .order_by(ledger.c.id)
            .limit(_BACKFILL_BATCH_SIZE)
        )
        if last_id is not None:
            select_statement = select_statement.where(ledger.c.id > last_id)
        rows = bind.execute(select_statement).all()
        if not rows:
            break
        updates = [
            {
                "b_id": str(raw_id),
                "b_expires_at": _parse_created_at(raw_created)
                + timedelta(days=LEGACY_LEDGER_RETENTION_DAYS),
            }
            for raw_id, raw_created in rows
        ]
        bind.execute(
            ledger.update()
            .where(ledger.c.id == sa.bindparam("b_id"))
            .values(expires_at=sa.bindparam("b_expires_at")),
            updates,
        )
        last_id = str(rows[-1][0])

    # 3. NOT NULL only once every row has a value; future raw inserts without
    # expires_at fail loudly.
    with op.batch_alter_table("operation_ledger", recreate=recreate) as batch:
        batch.alter_column(
            "expires_at",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )

    # 4. Deterministic purge index.
    op.create_index(
        "ix_operation_ledger_expires_at",
        "operation_ledger",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_operation_ledger_expires_at", table_name="operation_ledger")
    with op.batch_alter_table("operation_ledger", recreate=_recreate_mode()) as batch:
        batch.drop_column("expires_at")
