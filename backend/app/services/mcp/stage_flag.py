"""Shared DB-authoritative MCP stage flag and restore reset helper (plan 243 H1B).

One shared source: the ``instance_settings.mcp_stage_enabled`` row
(``"0"``/``"1"``) plus the trigger-maintained
``instance_settings.mcp_stage_enabled_generation`` row. ``SA_MCP_STAGE_ENABLED``
is only a one-time boot seed when the row is absent; the app snapshots
``(value, updated_at, generation)`` at boot and any live DB change fails closed
until restart. ``force_stage_flag_off`` is the factory-safe restore/boot reset:
it upserts the absent row off, deletes durable receipts, clears the volatile
stage store, audits reset-once through ``audit_events`` using one explicit
transaction strategy per caller and refreshes the app snapshot via the supplied
setter callback.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from nx_auth.audit import AuditEvent
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from ...auth.stores import StudyAuditSink as StudyAuditSink
from ...domain.models import ContextReceipt, InstanceSetting
from ...domain.payloads import AuditDetails

logger = logging.getLogger(__name__)

FLAG_KEY = "mcp_stage_enabled"
GENERATION_KEY = "mcp_stage_enabled_generation"
RESET_AUDIT_ACTION = "mcp.stage.restore_reset"
RESET_AUDIT_RESOURCE = "mcp_stage_enabled"
SQLITE_TRIGGER_INS = "trg_mcp_stage_enabled_ins"
SQLITE_TRIGGER_UPD = "trg_mcp_stage_enabled_upd"
PG_TRIGGER = "trg_mcp_stage_enabled"
PG_FUNCTION = "mcp_stage_enabled_generation_bump"

StageSnapshot = tuple[str, datetime, int]
SnapshotSetter = Callable[[StageSnapshot | None], None]


class StageFlagError(RuntimeError):
    """Fail-closed stage flag helper failure with a fixed content-free code."""

    code = "stage_flag_reset_failed"

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.code
        super().__init__(self.detail)


def _now_naive(now: datetime | None = None) -> datetime:
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC).replace(tzinfo=None)
    return current.astimezone(UTC).replace(tzinfo=None)


def canonical_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _pg_schema(session: Session) -> str:
    schema = session.execute(text("SELECT current_schema()")).scalar_one()
    return str(schema)


def _dialect(session: Session) -> str:
    bind = session.get_bind()
    return str(bind.dialect.name)


def _ensure_generation_row(session: Session) -> None:
    row = session.get(InstanceSetting, GENERATION_KEY)
    if row is None:
        session.add(
            InstanceSetting(
                key=GENERATION_KEY,
                value="0",
                updated_at=_now_naive(),
            )
        )
        session.flush()
        return
    raw = str(row.value).strip()
    if not raw.isdigit():
        row.value = "0"
        row.updated_at = _now_naive()
        session.flush()


def _sqlite_triggers_present(session: Session) -> bool:
    rows = (
        session.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name IN (:ins, :upd)"),
            {"ins": SQLITE_TRIGGER_INS, "upd": SQLITE_TRIGGER_UPD},
        )
        .scalars()
        .all()
    )
    return set(rows) == {SQLITE_TRIGGER_INS, SQLITE_TRIGGER_UPD}


def _install_sqlite_triggers(session: Session) -> None:
    session.execute(
        text(
            f"CREATE TRIGGER IF NOT EXISTS {SQLITE_TRIGGER_INS} "
            "AFTER INSERT ON instance_settings FOR EACH ROW "
            "WHEN (NEW.key = 'mcp_stage_enabled') BEGIN "
            "UPDATE instance_settings SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
            "WHERE key = 'mcp_stage_enabled_generation'; END"
        )
    )
    session.execute(
        text(
            f"CREATE TRIGGER IF NOT EXISTS {SQLITE_TRIGGER_UPD} "
            "AFTER UPDATE OF value ON instance_settings FOR EACH ROW "
            "WHEN (NEW.key = 'mcp_stage_enabled' AND NEW.value IS NOT OLD.value) BEGIN "
            "UPDATE instance_settings SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
            "WHERE key = 'mcp_stage_enabled_generation'; END"
        )
    )


_PG_FUNCTION_TOKENS = (
    "tg_op = 'insert'",
    "tg_op = 'update'",
    "new.key = 'mcp_stage_enabled'",
    "new.value is distinct from old.value",
    "mcp_stage_enabled_generation",
)
_PG_TRIGGER_TOKENS = (
    "after insert or update on",
    "for each row",
    "new.key",
    "mcp_stage_enabled",
    PG_FUNCTION.lower(),
)


def _postgres_function_definition(session: Session, schema: str) -> str:
    row = session.execute(
        text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_type ty ON ty.oid = p.prorettype "
            "WHERE n.nspname = :schema AND p.proname = :name "
            "AND p.pronargs = 0 AND ty.typname = 'trigger'"
        ),
        {"schema": schema, "name": PG_FUNCTION},
    ).first()
    return "" if row is None else str(row[0])


def _postgres_trigger_definition(session: Session, schema: str) -> str:
    row = session.execute(
        text(
            "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t "
            "JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = :schema AND c.relname = 'instance_settings' "
            "AND t.tgname = :name AND NOT t.tgisinternal"
        ),
        {"schema": schema, "name": PG_TRIGGER},
    ).first()
    return "" if row is None else str(row[0])


def _postgres_function_matches(definition: str) -> bool:
    if not definition:
        return False
    lowered = definition.lower()
    return all(token in lowered for token in _PG_FUNCTION_TOKENS)


def _postgres_trigger_matches(definition: str) -> bool:
    if not definition:
        return False
    lowered = definition.lower()
    return all(token in lowered for token in _PG_TRIGGER_TOKENS)


def _create_postgres_function(session: Session, schema: str) -> None:
    table = f"{_quote(schema)}.instance_settings"
    function = f"{_quote(schema)}.{PG_FUNCTION}"
    session.execute(
        text(
            f"CREATE OR REPLACE FUNCTION {function}() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ "
            "BEGIN "
            "IF TG_OP = 'INSERT' THEN "
            "IF NEW.key = 'mcp_stage_enabled' THEN "
            f"UPDATE {table} SET value = (COALESCE(NULLIF(value, '')::bigint, 0) + 1)::text "
            "WHERE key = 'mcp_stage_enabled_generation'; "
            "END IF; "
            "RETURN NEW; "
            "ELSIF TG_OP = 'UPDATE' THEN "
            "IF NEW.key = 'mcp_stage_enabled' AND NEW.value IS DISTINCT FROM OLD.value THEN "
            f"UPDATE {table} SET value = (COALESCE(NULLIF(value, '')::bigint, 0) + 1)::text "
            "WHERE key = 'mcp_stage_enabled_generation'; "
            "END IF; "
            "RETURN NEW; "
            "END IF; "
            "RETURN NEW; "
            "END; $$"
        )
    )


def _create_postgres_trigger(session: Session, schema: str) -> None:
    table = f"{_quote(schema)}.instance_settings"
    function = f"{_quote(schema)}.{PG_FUNCTION}"
    session.execute(text(f"DROP TRIGGER IF EXISTS {PG_TRIGGER} ON {table}"))
    session.execute(
        text(
            f"CREATE TRIGGER {PG_TRIGGER} AFTER INSERT OR UPDATE ON {table} "
            "FOR EACH ROW WHEN (NEW.key = 'mcp_stage_enabled') "
            f"EXECUTE FUNCTION {function}()"
        )
    )


def _install_postgres_triggers(session: Session) -> None:
    """Verify owner-installed objects first; only repair when missing/wrong.

    The production app role is DML-only and must not need DDL privileges on
    boot/restore. Missing/wrong objects fall through to repair DDL, which
    fails closed as ``stage_flag_reset_failed`` when the role cannot DDL and
    is left for the owner migration/boot retry.
    """
    schema = _pg_schema(session)
    if not _postgres_function_matches(_postgres_function_definition(session, schema)):
        _create_postgres_function(session, schema)
    if not _postgres_trigger_matches(_postgres_trigger_definition(session, schema)):
        _create_postgres_trigger(session, schema)


def ensure_stage_flag_schema(session: Session) -> None:
    """Seed the generation row and repair the defined trigger set if missing."""
    try:
        _ensure_generation_row(session)
        dialect = _dialect(session)
        if dialect == "sqlite":
            if not _sqlite_triggers_present(session):
                _install_sqlite_triggers(session)
        elif dialect == "postgresql":
            _install_postgres_triggers(session)
    except StageFlagError:
        raise
    except Exception as error:
        raise StageFlagError("stage_flag_reset_failed") from error


def read_live_stage_flag_snapshot(session: Session) -> StageSnapshot | None:
    flag_row = session.get(InstanceSetting, FLAG_KEY)
    generation_row = session.get(InstanceSetting, GENERATION_KEY)
    if flag_row is None or generation_row is None:
        return None
    raw_generation = str(generation_row.value).strip()
    if not raw_generation.isdigit():
        return None
    return (
        str(flag_row.value),
        canonical_utc(flag_row.updated_at),
        int(raw_generation),
    )


def stage_flag_live_enabled(session: Session) -> bool:
    live = read_live_stage_flag_snapshot(session)
    return live is not None and live[0] == "1"


def effective_stage_flag(session: Session, snapshot: StageSnapshot | None) -> bool:
    if snapshot is None:
        return False
    live = read_live_stage_flag_snapshot(session)
    return live is not None and live == snapshot and snapshot[0] == "1"


def seed_stage_flag_boot(
    session_factory: sessionmaker[Session],
    *,
    env_enabled: bool,
    now: datetime | None = None,
) -> StageSnapshot:
    """Seed env only when the row is absent; return the canonical boot tuple."""
    try:
        with session_factory() as session:
            ensure_stage_flag_schema(session)
            row = session.get(InstanceSetting, FLAG_KEY)
            if row is None:
                seeded = "1" if env_enabled else "0"
                session.add(
                    InstanceSetting(
                        key=FLAG_KEY,
                        value=seeded,
                        updated_at=_now_naive(now),
                    )
                )
                session.flush()
            else:
                row_value = str(row.value)
                if env_enabled != (row_value == "1"):
                    logger.info("mcp_stage_env_ignored")
            session.flush()
            session.expire_all()
            snapshot = read_live_stage_flag_snapshot(session)
            if snapshot is None:
                raise StageFlagError("stage_flag_reset_failed")
            session.commit()
            return snapshot
    except StageFlagError:
        raise
    except Exception as error:
        raise StageFlagError("stage_flag_reset_failed") from error


def _store_has_payloads(stage_store: Any) -> bool:
    if stage_store is None:
        return False
    for name in ("raw_entry_count", "entry_count", "pending_count", "live_count"):
        method = getattr(stage_store, name, None)
        if callable(method):
            try:
                return int(method()) > 0
            except Exception:
                return False
    if isinstance(stage_store, dict):
        return bool(stage_store)
    try:
        return len(stage_store) > 0
    except Exception:
        return False


def _clear_stage_store(stage_store: Any) -> None:
    if stage_store is None:
        return
    for name in ("clear_all", "clear", "reset"):
        method = getattr(stage_store, name, None)
        if callable(method):
            method()
            return


def _audit_event(
    *,
    reason: str,
    receipts_deleted: bool,
    payloads_cleared: bool,
) -> AuditEvent:
    details: AuditDetails = {
        "reason": reason[:200],
        "receipts_deleted": "true" if receipts_deleted else "false",
        "payloads_cleared": "true" if payloads_cleared else "false",
    }
    return AuditEvent(
        actor="system",
        action=RESET_AUDIT_ACTION,
        resource=RESET_AUDIT_RESOURCE,
        outcome="ok",
        details={key: str(value) for key, value in details.items()},
    )


def _sink_for_session(session: Session) -> StudyAuditSink:
    return StudyAuditSink(sessionmaker(bind=session.get_bind()))


def _record_audit_commit_then_best_effort(session: Session, event: AuditEvent) -> None:
    try:
        factory = sessionmaker(bind=session.get_bind())
        with factory() as audit_session:
            sink = StudyAuditSink(factory)
            sink.record_in_session(audit_session, event)
            audit_session.commit()
    except Exception:
        logger.warning("stage_flag_reset_audit_failed")


def _record_audit_savepoint(session: Session, event: AuditEvent) -> None:
    try:
        sink = _sink_for_session(session)
        with session.begin_nested():
            sink.record_in_session(session, event)
    except Exception:
        logger.warning("stage_flag_reset_audit_failed")


def force_stage_flag_off(
    session: Session,
    *,
    reason: str,
    audit_mode: Literal["commit_then_audit", "savepoint"],
    stage_store: Any | None = None,
    snapshot_setter: SnapshotSetter | None = None,
) -> bool:
    """Upsert the stage flag off, purge receipts/payloads and audit reset-once."""
    if audit_mode not in {"commit_then_audit", "savepoint"}:
        raise ValueError("audit_mode must be commit_then_audit or savepoint")
    try:
        ensure_stage_flag_schema(session)
        now = _now_naive()
        row = session.get(InstanceSetting, FLAG_KEY)
        flag_changed = row is None or str(row.value) != "0"
        had_receipts = (
            int(session.scalar(select(func.count()).select_from(ContextReceipt)) or 0) > 0
        )
        had_payloads = _store_has_payloads(stage_store)
        if row is None:
            session.add(
                InstanceSetting(
                    key=FLAG_KEY,
                    value="0",
                    updated_at=now,
                )
            )
        else:
            row.value = "0"
            row.updated_at = now
        session.flush()
        session.execute(delete(ContextReceipt))
        session.flush()
        _clear_stage_store(stage_store)
        session.expire_all()
        snapshot = read_live_stage_flag_snapshot(session)
        if snapshot is None:
            raise StageFlagError("stage_flag_reset_failed")
        reset = flag_changed or had_receipts or had_payloads
        event = (
            _audit_event(
                reason=reason,
                receipts_deleted=had_receipts,
                payloads_cleared=had_payloads,
            )
            if reset
            else None
        )
        if audit_mode == "commit_then_audit":
            session.commit()
            if snapshot_setter is not None:
                snapshot_setter(snapshot)
            if event is not None:
                _record_audit_commit_then_best_effort(session, event)
        else:
            if event is not None:
                _record_audit_savepoint(session, event)
            session.flush()
            if snapshot_setter is not None:
                snapshot_setter(snapshot)
        return reset
    except StageFlagError:
        raise
    except Exception as error:
        raise StageFlagError("stage_flag_reset_failed") from error


__all__ = [
    "FLAG_KEY",
    "GENERATION_KEY",
    "PG_FUNCTION",
    "PG_TRIGGER",
    "RESET_AUDIT_ACTION",
    "RESET_AUDIT_RESOURCE",
    "SQLITE_TRIGGER_INS",
    "SQLITE_TRIGGER_UPD",
    "SnapshotSetter",
    "StageFlagError",
    "StageSnapshot",
    "canonical_utc",
    "effective_stage_flag",
    "ensure_stage_flag_schema",
    "force_stage_flag_off",
    "read_live_stage_flag_snapshot",
    "seed_stage_flag_boot",
    "stage_flag_live_enabled",
]
