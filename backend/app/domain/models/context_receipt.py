"""Durable staged-selection receipt metadata (plan 243 H1B).

No selection text, label, question, locator, client label or content digest
is stored here: only ids, closed enums, byte size, timestamps, keyed MACs
and keyed claim hashes. The bounded payload lives only in the app process's
volatile store and never enters SQLite/PostgreSQL, blobs, files or backups.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from ...core.vocab import (
    ContextReceiptReason,
    ContextReceiptRetention,
    ContextReceiptStatus,
    EvidenceCreatedVia,
    McpClientKind,
    StageIntent,
    StageSelectionKind,
)
from ...storage.db import Base as Base
from ..schema_contract import vocab_check as vocab_check
from .core import new_uuid as new_uuid
from .core import utcnow as utcnow

_UUID = Uuid(as_uuid=False)

_UUIDV4_SQLITE_CHECK = (
    "length(operation_id) = 36 AND operation_id GLOB "
    "'[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-"
    "4[0-9a-f][0-9a-f][0-9a-f]-"
    "[89ab][0-9a-f][0-9a-f][0-9a-f]-"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f]'"
)
_UUIDV4_POSTGRES_CHECK = (
    "operation_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'"
)


class ContextReceipt(Base):
    """Minimal durable receipt row for one staged selection."""

    __tablename__ = "context_receipts"
    __table_args__ = (
        UniqueConstraint("id", "profile_id", name="uq_context_receipts_id_profile"),
        Index(
            "uq_context_receipts_binding_operation",
            "binding_id",
            "operation_id",
            unique=True,
        ),
        Index("ix_context_receipts_profile_status_created", "profile_id", "status", "created_at"),
        Index("ix_context_receipts_profile_created", "profile_id", "created_at"),
        Index(
            "ix_context_receipts_binding_epoch_status",
            "binding_id",
            "binding_epoch",
            "status",
        ),
        Index("ix_context_receipts_expires", "expires_at"),
        Index("ix_context_receipts_purge_after", "purge_after"),
        Index("ix_context_receipts_suggested_course", "suggested_course_id"),
        ForeignKeyConstraint(
            ["binding_id", "profile_id"],
            ["mcp_bindings.id", "mcp_bindings.profile_id"],
            ondelete="CASCADE",
            name="fk_context_receipts_binding_profile",
        ),
        CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        CheckConstraint("operation_id <> ''", name="operation_id_nonempty"),
        CheckConstraint("binding_epoch >= 1", name="binding_epoch_positive"),
        CheckConstraint("request_mac <> ''", name="request_mac_nonempty"),
        CheckConstraint("request_mac_version <> ''", name="request_mac_version_nonempty"),
        CheckConstraint(
            "byte_size > 0 AND byte_size <= 65536",
            name="byte_size_bounded",
        ),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        CheckConstraint(
            "purge_after >= expires_at",
            name="purge_after_not_before_expires",
        ),
        CheckConstraint(
            "(status IN ('claimed', 'consumed') AND claimed_at IS NOT NULL "
            "AND claim_nonce_hash IS NOT NULL AND claim_session_hash IS NOT NULL "
            "AND claim_mac_version IS NOT NULL) OR "
            "(status NOT IN ('claimed', 'consumed') AND "
            "(status <> 'staged' OR (claimed_at IS NULL AND claim_nonce_hash IS NULL "
            "AND claim_session_hash IS NULL AND claim_mac_version IS NULL)))",
            name="claim_fields_consistent",
        ),
        CheckConstraint(
            "status NOT IN ('consumed', 'discarded', 'expired', 'revoked') "
            "OR decided_at IS NOT NULL",
            name="decided_at_for_terminal",
        ),
        CheckConstraint(
            "(status = 'consumed' AND retention IS NOT NULL) OR "
            "(status <> 'consumed' AND retention IS NULL)",
            name="retention_iff_consumed",
        ),
        CheckConstraint(
            "(status IN ('staged', 'claimed', 'consumed', 'discarded') "
            "AND expire_reason IS NULL) OR "
            "(status IN ('expired', 'revoked') AND expire_reason IS NOT NULL)",
            name="expire_reason_consistent",
        ),
        CheckConstraint(
            "(status = 'consumed' AND result_evidence_id IS NOT NULL) OR "
            "(status <> 'consumed' AND result_evidence_id IS NULL)",
            name="result_evidence_iff_consumed",
        ),
        CheckConstraint(_UUIDV4_SQLITE_CHECK, name="operation_id_uuidv4").ddl_if(dialect="sqlite"),
        CheckConstraint(_UUIDV4_POSTGRES_CHECK, name="operation_id_uuidv4").ddl_if(
            dialect="postgresql"
        ),
        vocab_check("client_kind", McpClientKind),
        vocab_check("created_via", EvidenceCreatedVia),
        vocab_check("status", ContextReceiptStatus),
        vocab_check("expire_reason", ContextReceiptReason, nullable=True),
        vocab_check("intent", StageIntent),
        vocab_check("selection_kind", StageSelectionKind),
        vocab_check("retention", ContextReceiptRetention, nullable=True),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    binding_id: Mapped[str] = mapped_column(_UUID, nullable=False)
    binding_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    client_id: Mapped[str] = mapped_column(String(200), nullable=False)
    client_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    created_via: Mapped[str] = mapped_column(String(30), nullable=False)
    operation_id: Mapped[str] = mapped_column(String(36), nullable=False)
    request_mac: Mapped[str] = mapped_column(String(64), nullable=False)
    request_mac_version: Mapped[str] = mapped_column(
        String(20), nullable=False, default="v1", server_default="v1"
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    expire_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    intent: Mapped[str] = mapped_column(String(20), nullable=False)
    selection_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    has_question: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    suggested_course_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("courses.id", ondelete="SET NULL"), nullable=True
    )
    suggested_node_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    claim_nonce_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_session_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_mac_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_evidence_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    retention: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


__all__ = ["ContextReceipt"]
