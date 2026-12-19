"""Account-scoped AI providers and personal task overrides (plan 243).

Adds ``providers.scope``/``providers.user_id`` (system or a ``users`` account
shared by all of that account's profiles), deterministic ``provider:<id>`` /
``user:<user_id>:provider:<id>`` keyring refs, personal task/default tables,
and forbids embeddings overrides outside the system scope.

Irreversible downgrade loss: user-scoped providers/models, personal
assignments, and any course task/default embeddings rows cleaned up here
cannot be restored by downgrade.

Revision ID: 0054_study_ai_user_scope
Revises: 0053_study_proposals
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0054_study_ai_user_scope"
down_revision: str | None = "0053_study_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def upgrade() -> None:
    recreate = _recreate_mode()

    with op.batch_alter_table("providers", recreate=recreate) as batch:
        batch.add_column(
            sa.Column(
                "scope",
                sa.String(length=10),
                nullable=False,
                server_default="system",
            )
        )
        batch.add_column(sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.create_foreign_key(
            "fk_providers_user_id",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_check_constraint("scope_allowed", "scope IN ('system', 'user')")
        batch.create_check_constraint(
            "scope_user_consistent",
            "(scope = 'system' AND user_id IS NULL) OR (scope = 'user' AND user_id IS NOT NULL)",
        )
    # Backfill existing system rows to the canonical (hyphenated) UUID form.
    import uuid as _uuid

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, keyring_ref FROM providers WHERE scope = 'system'")
    ).fetchall()
    for raw_id, existing_ref in rows:
        try:
            canonical = str(_uuid.UUID(str(raw_id)))
        except ValueError:
            canonical = str(raw_id)
        expected = f"provider:{canonical}"
        if existing_ref != expected:
            bind.execute(
                sa.text(
                    "UPDATE providers SET keyring_ref = :ref "
                    "WHERE CAST(id AS TEXT) = CAST(:id AS TEXT)"
                ),
                {"ref": expected, "id": raw_id},
            )
    op.create_index(
        "uq_providers_system_name",
        "providers",
        ["name"],
        unique=True,
        sqlite_where=sa.text("scope = 'system'"),
        postgresql_where=sa.text("scope = 'system'"),
    )
    op.create_index(
        "uq_providers_user_name",
        "providers",
        ["user_id", "name"],
        unique=True,
        sqlite_where=sa.text("scope = 'user'"),
        postgresql_where=sa.text("scope = 'user'"),
    )
    op.create_index("ix_providers_scope_user_id", "providers", ["scope", "user_id"])

    op.create_table(
        "user_task_assignments",
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("task", sa.String(length=40), nullable=False),
        sa.Column("model_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("fallback_model_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_user_task_assignments_user_id",
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["models.id"],
            ondelete="SET NULL",
            name="fk_user_task_assignments_model_id",
        ),
        sa.ForeignKeyConstraint(
            ["fallback_model_id"],
            ["models.id"],
            ondelete="SET NULL",
            name="fk_user_task_assignments_fallback_model_id",
        ),
        sa.PrimaryKeyConstraint("user_id", "task", name="pk_user_task_assignments"),
        sa.CheckConstraint("task <> 'embeddings'", name="task_not_embeddings"),
    )

    op.create_table(
        "user_default_task_assignments",
        sa.Column("user_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("requires", sa.String(length=40), nullable=False),
        sa.Column("model_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("fallback_model_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_user_default_task_assignments_user_id",
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["models.id"],
            ondelete="SET NULL",
            name="fk_user_default_task_assignments_model_id",
        ),
        sa.ForeignKeyConstraint(
            ["fallback_model_id"],
            ["models.id"],
            ondelete="SET NULL",
            name="fk_user_default_task_assignments_fallback_model_id",
        ),
        sa.PrimaryKeyConstraint("user_id", "requires", name="pk_user_default_task_assignments"),
        sa.CheckConstraint("requires <> 'embeddings'", name="requires_not_embeddings"),
    )

    # Embeddings are system-only: course rows are retired and forbidden.
    op.execute(sa.text("DELETE FROM course_task_assignments WHERE task = 'embeddings'"))
    op.execute(sa.text("DELETE FROM course_default_task_assignments WHERE requires = 'embeddings'"))
    with op.batch_alter_table("course_task_assignments", recreate=recreate) as batch:
        batch.create_check_constraint("task_not_embeddings", "task <> 'embeddings'")
    with op.batch_alter_table("course_default_task_assignments", recreate=recreate) as batch:
        batch.create_check_constraint("requires_not_embeddings", "requires <> 'embeddings'")


def downgrade() -> None:
    recreate = _recreate_mode()

    with op.batch_alter_table("course_task_assignments", recreate=recreate) as batch:
        batch.drop_constraint("task_not_embeddings", type_="check")
    with op.batch_alter_table("course_default_task_assignments", recreate=recreate) as batch:
        batch.drop_constraint("requires_not_embeddings", type_="check")

    op.drop_table("user_default_task_assignments")
    op.drop_table("user_task_assignments")

    # Irreversible: personal providers/models and personal assignments are
    # removed from the database because the downgrade schema has no account
    # scope to hold them. Keyring entries are NOT deleted by Alembic (it has
    # no keyring access): operator runbook in docs/dev/security.md records the
    # deterministic cleanup before downgrade; any remaining entries stay inert.
    _user_provider_models = (
        "SELECT id FROM models WHERE provider_id IN (SELECT id FROM providers WHERE scope = 'user')"
    )
    for table, columns in (
        ("task_assignments", ("model_id", "fallback_model_id")),
        ("default_task_assignments", ("model_id", "fallback_model_id")),
        ("course_task_assignments", ("model_id", "fallback_model_id")),
        ("course_default_task_assignments", ("model_id",)),
    ):
        for column in columns:
            op.execute(
                sa.text(
                    f"UPDATE {table} SET {column} = NULL "
                    f"WHERE {column} IN ({_user_provider_models})"
                )
            )
    op.execute(
        sa.text(
            "DELETE FROM models WHERE provider_id IN "
            "(SELECT id FROM providers WHERE scope = 'user')"
        )
    )
    op.execute(sa.text("DELETE FROM providers WHERE scope = 'user'"))
    op.drop_index("ix_providers_scope_user_id", table_name="providers")
    op.drop_index("uq_providers_user_name", table_name="providers")
    op.drop_index("uq_providers_system_name", table_name="providers")
    with op.batch_alter_table("providers", recreate=recreate) as batch:
        batch.drop_constraint("fk_providers_user_id", type_="foreignkey")
        batch.drop_constraint("scope_user_consistent", type_="check")
        batch.drop_constraint("scope_allowed", type_="check")
        batch.drop_column("user_id")
        batch.drop_column("scope")
