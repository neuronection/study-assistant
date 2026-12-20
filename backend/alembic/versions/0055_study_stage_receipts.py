"""Durable staged-selection receipts, local-IPC audit via and stage flag.

Plan 243 H1B T2a: adds the profile-scoped ``context_receipts`` metadata table
(no payload/content columns; volatile payload stays in the app process),
``study_evidence.client_binding_id`` provenance, the ``local_ipc``
``mcp_audit.created_via`` CHECK value, composite ownership unique indexes on
``mcp_bindings``/``courses``, and the DB-authoritative
``instance_settings.mcp_stage_enabled`` generation trigger set.

Upgrade is idempotent for the trigger set/function and generation seed.
Downgrade sets ``mcp_stage_enabled`` off (inserting ``"0"`` when absent), drops
the defined trigger set/function and deletes the generation row before dropping
the new schema. Irreversible: context receipt rows and evidence
``client_binding_id`` provenance are deleted/dropped; any ``local_ipc`` audit
rows are mapped to the nearest retained via ``stdio`` (operational audit only).

Revision ID: 0055_study_stage_receipts
Revises: 0054_study_ai_user_scope
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import sqlalchemy as sa

from alembic import op

revision: str = "0055_study_stage_receipts"
down_revision: str | None = "0054_study_ai_user_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FLAG_KEY = "mcp_stage_enabled"
_GENERATION_KEY = "mcp_stage_enabled_generation"
_SQLITE_TRIGGER_INS = "trg_mcp_stage_enabled_ins"
_SQLITE_TRIGGER_UPD = "trg_mcp_stage_enabled_upd"
_PG_TRIGGER = "trg_mcp_stage_enabled"
_PG_FUNCTION = "mcp_stage_enabled_generation_bump"

_AUDIT_VIAS_OLD = "'stdio', 'http', 'management', 'exchange'"
_AUDIT_VIAS_NEW = "'stdio', 'http', 'local_ipc', 'management', 'exchange'"

_UUIDV4_SQLITE = (
    "length(operation_id) = 36 AND operation_id GLOB "
    "'[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-"
    "4[0-9a-f][0-9a-f][0-9a-f]-"
    "[89ab][0-9a-f][0-9a-f][0-9a-f]-"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f]'"
)
_UUIDV4_POSTGRES = (
    "operation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'"
)


def _recreate_mode() -> Literal["auto", "always"]:
    return "always" if op.get_bind().dialect.name == "sqlite" else "auto"


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _pg_schema(bind: Any) -> str:
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar_one()
    return str(schema)


def _seed_generation(bind: Any, now: datetime) -> None:
    row = bind.execute(
        sa.text("SELECT value FROM instance_settings WHERE key = :key"),
        {"key": _GENERATION_KEY},
    ).first()
    if row is None:
        bind.execute(
            sa.text(
                "INSERT INTO instance_settings (key, value, updated_at) "
                "VALUES (:key, :value, :updated_at)"
            ),
            {"key": _GENERATION_KEY, "value": "0", "updated_at": now},
        )
        return
    raw = str(row[0])
    if not raw.isdigit():
        bind.execute(
            sa.text(
                "UPDATE instance_settings SET value = :value, updated_at = :updated_at "
                "WHERE key = :key"
            ),
            {"key": _GENERATION_KEY, "value": "0", "updated_at": now},
        )


def _install_triggers(bind: Any, now: datetime) -> None:
    _seed_generation(bind, now)
    dialect = bind.dialect.name
    if dialect == "sqlite":
        bind.exec_driver_sql(
            f"CREATE TRIGGER IF NOT EXISTS {_SQLITE_TRIGGER_INS} "
            "AFTER INSERT ON instance_settings FOR EACH ROW "
            "WHEN (NEW.key = 'mcp_stage_enabled') BEGIN "
            "UPDATE instance_settings SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
            "WHERE key = 'mcp_stage_enabled_generation'; END"
        )
        bind.exec_driver_sql(
            f"CREATE TRIGGER IF NOT EXISTS {_SQLITE_TRIGGER_UPD} "
            "AFTER UPDATE OF value ON instance_settings FOR EACH ROW "
            "WHEN (NEW.key = 'mcp_stage_enabled' AND NEW.value IS NOT OLD.value) BEGIN "
            "UPDATE instance_settings SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
            "WHERE key = 'mcp_stage_enabled_generation'; END"
        )
        return
    if dialect == "postgresql":
        schema = _pg_schema(bind)
        table = f"{_quote(schema)}.instance_settings"
        function = f"{_quote(schema)}.{_PG_FUNCTION}"
        bind.exec_driver_sql(
            f"CREATE OR REPLACE FUNCTION {function}() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ "
            "BEGIN "
            "IF TG_OP = 'INSERT' THEN "
            "IF NEW.key = 'mcp_stage_enabled' THEN "
            f"UPDATE {table} SET value = "
            "(COALESCE(NULLIF(value, '')::bigint, 0) + 1)::text "
            "WHERE key = 'mcp_stage_enabled_generation'; "
            "END IF; "
            "RETURN NEW; "
            "ELSIF TG_OP = 'UPDATE' THEN "
            "IF NEW.key = 'mcp_stage_enabled' AND NEW.value IS DISTINCT FROM OLD.value THEN "
            f"UPDATE {table} SET value = "
            "(COALESCE(NULLIF(value, '')::bigint, 0) + 1)::text "
            "WHERE key = 'mcp_stage_enabled_generation'; "
            "END IF; "
            "RETURN NEW; "
            "END IF; "
            "RETURN NEW; "
            "END; $$"
        )
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {_PG_TRIGGER} ON {table}")
        bind.exec_driver_sql(
            f"CREATE TRIGGER {_PG_TRIGGER} AFTER INSERT OR UPDATE ON {table} "
            "FOR EACH ROW WHEN (NEW.key = 'mcp_stage_enabled') "
            f"EXECUTE FUNCTION {function}()"
        )


def _remove_triggers_and_generation(bind: Any) -> None:
    dialect = bind.dialect.name
    if dialect == "sqlite":
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {_SQLITE_TRIGGER_UPD}")
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {_SQLITE_TRIGGER_INS}")
    elif dialect == "postgresql":
        schema = _pg_schema(bind)
        table = f"{_quote(schema)}.instance_settings"
        function = f"{_quote(schema)}.{_PG_FUNCTION}"
        bind.exec_driver_sql(f"DROP TRIGGER IF EXISTS {_PG_TRIGGER} ON {table}")
        bind.exec_driver_sql(f"DROP FUNCTION IF EXISTS {function}()")
    if bind.dialect.has_table(bind, "instance_settings"):
        bind.execute(
            sa.text("DELETE FROM instance_settings WHERE key = :key"),
            {"key": _GENERATION_KEY},
        )


def _force_flag_row_off(bind: Any, now: datetime) -> None:
    if not bind.dialect.has_table(bind, "instance_settings"):
        return
    row = bind.execute(
        sa.text("SELECT value FROM instance_settings WHERE key = :key"),
        {"key": _FLAG_KEY},
    ).first()
    if row is None:
        bind.execute(
            sa.text(
                "INSERT INTO instance_settings (key, value, updated_at) "
                "VALUES (:key, '0', :updated_at)"
            ),
            {"key": _FLAG_KEY, "updated_at": now},
        )
    else:
        bind.execute(
            sa.text(
                "UPDATE instance_settings SET value = '0', updated_at = :updated_at "
                "WHERE key = :key"
            ),
            {"key": _FLAG_KEY, "updated_at": now},
        )


def upgrade() -> None:
    bind = op.get_bind()
    recreate = _recreate_mode()
    now = datetime.now(UTC).replace(tzinfo=None)

    op.create_index(
        "uq_mcp_bindings_id_profile",
        "mcp_bindings",
        ["id", "profile_id"],
        unique=True,
    )
    op.create_index(
        "uq_courses_id_profile",
        "courses",
        ["id", "profile_id"],
        unique=True,
    )

    with op.batch_alter_table("study_evidence", recreate=recreate) as batch:
        batch.add_column(sa.Column("client_binding_id", sa.Uuid(as_uuid=False), nullable=True))
        batch.create_foreign_key(
            "fk_study_evidence_client_binding_id",
            "mcp_bindings",
            ["client_binding_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index(
            "ix_study_evidence_client_binding_id",
            ["client_binding_id"],
        )

    uuid_check = _UUIDV4_SQLITE if bind.dialect.name == "sqlite" else _UUIDV4_POSTGRES
    op.create_table(
        "context_receipts",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("profile_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("binding_id", sa.Uuid(as_uuid=False), nullable=False),
        sa.Column("binding_epoch", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("client_kind", sa.String(length=20), nullable=False),
        sa.Column("created_via", sa.String(length=30), nullable=False),
        sa.Column("operation_id", sa.String(length=36), nullable=False),
        sa.Column("request_mac", sa.String(length=64), nullable=False),
        sa.Column(
            "request_mac_version",
            sa.String(length=20),
            nullable=False,
            server_default="v1",
        ),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("expire_reason", sa.String(length=40), nullable=True),
        sa.Column("intent", sa.String(length=20), nullable=False),
        sa.Column("selection_kind", sa.String(length=10), nullable=False),
        sa.Column(
            "has_question",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("suggested_course_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("suggested_node_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("claim_nonce_hash", sa.String(length=64), nullable=True),
        sa.Column("claim_session_hash", sa.String(length=64), nullable=True),
        sa.Column("claim_mac_version", sa.String(length=20), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_evidence_id", sa.Uuid(as_uuid=False), nullable=True),
        sa.Column("retention", sa.String(length=20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("purge_after", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
            ondelete="CASCADE",
            name="fk_context_receipts_profile_id",
        ),
        sa.ForeignKeyConstraint(
            ["binding_id", "profile_id"],
            ["mcp_bindings.id", "mcp_bindings.profile_id"],
            ondelete="CASCADE",
            name="fk_context_receipts_binding_profile",
        ),
        sa.ForeignKeyConstraint(
            ["suggested_course_id"],
            ["courses.id"],
            ondelete="SET NULL",
            name="fk_context_receipts_suggested_course_id",
        ),
        sa.UniqueConstraint("id", "profile_id", name="uq_context_receipts_id_profile"),
        sa.CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        sa.CheckConstraint("operation_id <> ''", name="operation_id_nonempty"),
        sa.CheckConstraint("binding_epoch >= 1", name="binding_epoch_positive"),
        sa.CheckConstraint("request_mac <> ''", name="request_mac_nonempty"),
        sa.CheckConstraint("request_mac_version <> ''", name="request_mac_version_nonempty"),
        sa.CheckConstraint(
            "byte_size > 0 AND byte_size <= 65536",
            name="byte_size_bounded",
        ),
        sa.CheckConstraint("expires_at > created_at", name="expires_after_created"),
        sa.CheckConstraint(
            "purge_after >= expires_at",
            name="purge_after_not_before_expires",
        ),
        sa.CheckConstraint(
            "(status IN ('claimed', 'consumed') AND claimed_at IS NOT NULL "
            "AND claim_nonce_hash IS NOT NULL AND claim_session_hash IS NOT NULL "
            "AND claim_mac_version IS NOT NULL) OR "
            "(status NOT IN ('claimed', 'consumed') AND "
            "(status <> 'staged' OR (claimed_at IS NULL AND claim_nonce_hash IS NULL "
            "AND claim_session_hash IS NULL AND claim_mac_version IS NULL)))",
            name="claim_fields_consistent",
        ),
        sa.CheckConstraint(
            "status NOT IN ('consumed', 'discarded', 'expired', 'revoked') "
            "OR decided_at IS NOT NULL",
            name="decided_at_for_terminal",
        ),
        sa.CheckConstraint(
            "(status = 'consumed' AND retention IS NOT NULL) OR "
            "(status <> 'consumed' AND retention IS NULL)",
            name="retention_iff_consumed",
        ),
        sa.CheckConstraint(
            "(status IN ('staged', 'claimed', 'consumed', 'discarded') "
            "AND expire_reason IS NULL) OR "
            "(status IN ('expired', 'revoked') AND expire_reason IS NOT NULL)",
            name="expire_reason_consistent",
        ),
        sa.CheckConstraint(
            "(status = 'consumed' AND result_evidence_id IS NOT NULL) OR "
            "(status <> 'consumed' AND result_evidence_id IS NULL)",
            name="result_evidence_iff_consumed",
        ),
        sa.CheckConstraint(uuid_check, name="operation_id_uuidv4"),
        sa.CheckConstraint(
            "client_kind IN ('harness', 'desktop', 'cli', 'other')",
            name="client_kind_allowed",
        ),
        sa.CheckConstraint(
            "created_via IN ('study_ui', 'desktop', 'external_harness')",
            name="created_via_allowed",
        ),
        sa.CheckConstraint(
            "status IN ('staged', 'claimed', 'consumed', 'discarded', 'expired', 'revoked')",
            name="status_allowed",
        ),
        sa.CheckConstraint(
            "expire_reason IS NULL OR expire_reason IN "
            "('ttl_expired', 'payload_unavailable', 'binding_revoked', "
            "'binding_expired', 'binding_epoch_changed', 'session_ended', 'stage_disabled')",
            name="expire_reason_allowed",
        ),
        sa.CheckConstraint(
            "intent IN ('explain', 'quiz', 'quote', 'theory')",
            name="intent_allowed",
        ),
        sa.CheckConstraint(
            "selection_kind IN ('text', 'code', 'cell')",
            name="selection_kind_allowed",
        ),
        sa.CheckConstraint(
            "retention IS NULL OR retention IN ('excerpt', 'reference_only', 'redacted')",
            name="retention_allowed",
        ),
    )
    for name, columns, unique in (
        (
            "uq_context_receipts_binding_operation",
            ["binding_id", "operation_id"],
            True,
        ),
        (
            "ix_context_receipts_profile_status_created",
            ["profile_id", "status", "created_at"],
            False,
        ),
        ("ix_context_receipts_profile_created", ["profile_id", "created_at"], False),
        (
            "ix_context_receipts_binding_epoch_status",
            ["binding_id", "binding_epoch", "status"],
            False,
        ),
        ("ix_context_receipts_expires", ["expires_at"], False),
        ("ix_context_receipts_purge_after", ["purge_after"], False),
        ("ix_context_receipts_suggested_course", ["suggested_course_id"], False),
    ):
        op.create_index(name, "context_receipts", columns, unique=unique)

    with op.batch_alter_table("mcp_audit", recreate=recreate) as batch:
        batch.drop_constraint("created_via_allowed", type_="check")
        batch.create_check_constraint("created_via_allowed", f"created_via IN ({_AUDIT_VIAS_NEW})")

    _install_triggers(bind, now)


def downgrade() -> None:
    bind = op.get_bind()
    recreate = _recreate_mode()
    now = datetime.now(UTC).replace(tzinfo=None)

    _force_flag_row_off(bind, now)
    _remove_triggers_and_generation(bind)

    op.drop_table("context_receipts")

    with op.batch_alter_table("study_evidence", recreate=recreate) as batch:
        batch.drop_index("ix_study_evidence_client_binding_id")
        batch.drop_constraint("fk_study_evidence_client_binding_id", type_="foreignkey")
        batch.drop_column("client_binding_id")

    op.drop_index("uq_courses_id_profile", table_name="courses")
    op.drop_index("uq_mcp_bindings_id_profile", table_name="mcp_bindings")

    bind.execute(
        sa.text("UPDATE mcp_audit SET created_via = 'stdio' WHERE created_via = 'local_ipc'")
    )
    with op.batch_alter_table("mcp_audit", recreate=recreate) as batch:
        batch.drop_constraint("created_via_allowed", type_="check")
        batch.create_check_constraint("created_via_allowed", f"created_via IN ({_AUDIT_VIAS_OLD})")
