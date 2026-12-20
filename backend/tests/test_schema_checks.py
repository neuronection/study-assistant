"""Closed-set CHECK twins behave at the database boundary (plan 81 B).

Every StrEnum-backed column must reject a value the vocabulary forbids and
accept each real member on a raw SQL path (no ORM validation involved).
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Column, Engine, create_engine, event, insert
from sqlalchemy.exc import IntegrityError

from app.core.vocab import SourceRefusalCode
from app.domain import (
    models,  # noqa: F401
    schema_contract,
)
from app.storage.db import Base


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _disable_foreign_keys(dbapi_connection: Any, _record: object) -> None:
        dbapi_connection.execute("PRAGMA foreign_keys=OFF")

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _placeholder(column: Column[Any]) -> Any:
    python_type = column.type.python_type
    if python_type is bool:
        return False
    if python_type is int:
        return 1
    if python_type is float:
        return 0.0
    if python_type is datetime:
        return datetime.now(UTC)
    if python_type is date:
        return date(2026, 1, 1)
    if python_type is str:
        return uuid4().hex if column.type.__class__.__name__ == "Uuid" else "probe"
    return []


def _row_values(table_name: str, column: str, value: str) -> dict[str, Any]:
    table = Base.metadata.tables[table_name]
    values: dict[str, Any] = {}
    if table_name == "context_receipts":
        now = datetime.now(UTC)
        expires = now + timedelta(minutes=10)
        status = "staged"
        expire_reason: str | None = None
        retention: str | None = None
        result_evidence_id: str | None = None
        decided_at: datetime | None = None
        claimed_at: datetime | None = None
        claim_nonce_hash: str | None = None
        claim_session_hash: str | None = None
        claim_mac_version: str | None = None
        if column == "status":
            status = value
            if status == "claimed":
                claimed_at = now
                claim_nonce_hash = "a" * 64
                claim_session_hash = "b" * 64
                claim_mac_version = "v1"
            elif status == "consumed":
                claimed_at = now
                claim_nonce_hash = "a" * 64
                claim_session_hash = "b" * 64
                claim_mac_version = "v1"
                decided_at = now
                retention = "excerpt"
                result_evidence_id = uuid4().hex
            elif status in {"discarded"}:
                decided_at = now
            elif status == "expired":
                decided_at = now
                expire_reason = "ttl_expired"
            elif status == "revoked":
                decided_at = now
                expire_reason = "binding_revoked"
        elif column == "expire_reason":
            status = "expired"
            decided_at = now
            expire_reason = value
        elif column == "retention":
            status = "consumed"
            claimed_at = now
            claim_nonce_hash = "a" * 64
            claim_session_hash = "b" * 64
            claim_mac_version = "v1"
            decided_at = now
            retention = value
            result_evidence_id = uuid4().hex
        values.update(
            {
                "id": uuid4().hex,
                "profile_id": uuid4().hex,
                "binding_id": uuid4().hex,
                "client_kind": "harness",
                "operation_id": str(uuid4()),
                "binding_epoch": 1,
                "client_id": "harness-client",
                "created_via": "external_harness",
                "request_mac": "a" * 64,
                "request_mac_version": "v1",
                "intent": "explain",
                "selection_kind": "text",
                "has_question": False,
                "byte_size": 10,
                "created_at": now,
                "updated_at": now,
                "expires_at": expires,
                "purge_after": expires + timedelta(hours=24),
                "status": status,
                "expire_reason": expire_reason,
                "retention": retention,
                "result_evidence_id": result_evidence_id,
                "decided_at": decided_at,
                "claimed_at": claimed_at,
                "claim_nonce_hash": claim_nonce_hash,
                "claim_session_hash": claim_session_hash,
                "claim_mac_version": claim_mac_version,
            }
        )
        values[column] = value
        return values
    for table_column in table.columns:
        if table_column.primary_key and table_column.autoincrement is True:
            continue
        if table_column.name == column:
            values[column] = value
            continue
        if not table_column.nullable and table_column.default is None:
            enum = schema_contract.CLOSED_SETS.get(f"{table_name}.{table_column.name}")
            if enum is not None:
                values[table_column.name] = next(iter(enum)).value
            else:
                values[table_column.name] = _placeholder(table_column)
    # Scope/owner consistency checks require the companion columns even
    # though they are nullable for the other scope.
    if table_name in {"ai_personas", "ai_persona_defaults"} and values.get("scope") == "user":
        values.setdefault("user_id", uuid4().hex)
        values.setdefault("scope_ref", uuid4().hex)
    if table_name == "providers" and values.get("scope") == "user":
        values["user_id"] = uuid4().hex
    if table_name == "source_revisions":
        if column == "refusal_code":
            values["projection_status"] = "refused"
        elif values.get("projection_status") == "refused":
            values.setdefault("refusal_code", next(iter(SourceRefusalCode)).value)
    return values


CASES = [
    (key, member.value)
    for key, enum in sorted(schema_contract.CLOSED_SETS.items())
    for member in enum
]


@pytest.mark.parametrize(("key", "value"), CASES)
def test_check_accepts_every_vocabulary_member(engine: Engine, key: str, value: str) -> None:
    table_name, _, column = key.partition(".")
    with engine.connect() as connection:
        transaction = connection.begin()
        table = Base.metadata.tables[table_name]
        connection.execute(insert(table).values(**_row_values(table_name, column, value)))
        transaction.rollback()


@pytest.mark.parametrize("key", sorted(schema_contract.CLOSED_SETS))
def test_check_rejects_unknown_value(engine: Engine, key: str) -> None:
    table_name, _, column = key.partition(".")
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            insert(Base.metadata.tables[table_name]).values(
                **_row_values(table_name, column, "not-a-member")
            )
        )
